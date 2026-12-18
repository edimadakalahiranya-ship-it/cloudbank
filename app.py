import os, re, uuid, decimal, logging, secrets, hmac
from datetime import datetime, timezone, timedelta
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, session, flash, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix
import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

# CloudBank Analytics — educational simulation only; never handles real money.
app = Flask(__name__)
app.config['SECRET_KEY']='cloudbank-local-development-key-2026'
app.secret_key = os.environ.get("FLASK_SECRET_KEY")
if not app.secret_key:
    raise RuntimeError("Set FLASK_SECRET_KEY to a long random value before starting the app.")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "false").lower() == "true", PERMANENT_SESSION_LIFETIME=timedelta(minutes=30))
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

@app.context_processor
def inject_csrf_token():
    def csrf_token():
        if "_csrf_token" not in session:
            session["_csrf_token"] = secrets.token_urlsafe(32)
        return session["_csrf_token"]
    return {"csrf_token": csrf_token}

@app.before_request
def protect_post_requests():
    if request.method == "POST":
        expected = session.get("_csrf_token", "")
        supplied = request.form.get("csrf_token", "")
        if not expected or not supplied or not hmac.compare_digest(expected, supplied):
            abort(400)

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("cloudbank")

AWS_REGION = os.environ.get("AWS_REGION", "ap-south-1")
USERS_TABLE_NAME = os.environ.get("USERS_TABLE", "CloudBank-Users")
TRANSACTIONS_TABLE_NAME = os.environ.get("TRANSACTIONS_TABLE", "CloudBank-Transactions")
SNS_TOPIC_ARN = os.environ.get("SNS_TOPIC_ARN", "")
dynamodb = boto3.resource("dynamodb", region_name=AWS_REGION)
users_table = dynamodb.Table(USERS_TABLE_NAME)
transactions_table = dynamodb.Table(TRANSACTIONS_TABLE_NAME)
sns = boto3.client("sns", region_name=AWS_REGION)

MONEY = decimal.Decimal


def money(value):
    try:
        amount = MONEY(str(value)).quantize(MONEY("0.01"))
        if not amount.is_finite() or amount <= 0 or amount > MONEY("100000000"):
            raise ValueError
        return amount
    except (decimal.InvalidOperation, ValueError, TypeError):
        raise ValueError("Enter a valid amount greater than ₹0 and within the allowed limit.")


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def notify(subject, message):
    if not SNS_TOPIC_ARN:
        log.info("SNS_TOPIC_ARN not configured; alert not sent: %s", subject)
        return
    try:
        sns.publish(TopicArn=SNS_TOPIC_ARN, Subject=subject[:100], Message=message)
    except ClientError:
        log.exception("SNS publish failed")


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not session.get("user_id"):
            flash("Please sign in to continue.", "warning")
            return redirect(url_for("login"))
        return fn(*args, **kwargs)
    return wrapper


def get_user(user_id=None):
    uid = user_id or session.get("user_id")
    if not uid:
        return None
    result = users_table.get_item(Key={"user_id": uid}, ConsistentRead=True)
    return result.get("Item")


def transaction_item(account_id, user_id, txn_type, amount, balance_after, description, reference, stamp=None, txn_id=None, suffix=""):
    stamp = stamp or now_iso()
    txn_id = txn_id or str(uuid.uuid4())
    return {
        "account_id": account_id,
        "transaction_key": f"{stamp}#{txn_id}{suffix}",
        "transaction_id": txn_id,
        "user_id": user_id,
        "created_at": stamp,
        "txn_type": txn_type,
        "amount": str(amount),
        "balance_after": str(balance_after),
        "description": description[:180],
        "reference": reference
    }


def commit_single_transaction(user, txn_type, amount, new_balance, description, reference):
    item = transaction_item(user["account_id"], user["user_id"], txn_type, amount, new_balance, description, reference)
    dynamodb.meta.client.transact_write_items(TransactItems=[
        {"Update": {"TableName": USERS_TABLE_NAME, "Key": {"user_id": {"S": user["user_id"]}}, "UpdateExpression": "SET balance = :new", "ConditionExpression": "balance = :old", "ExpressionAttributeValues": {":new": {"S": str(new_balance)}, ":old": {"S": str(MONEY(user["balance"]))}}}},
        {"Put": {"TableName": TRANSACTIONS_TABLE_NAME, "Item": {k: {"S": str(v)} for k, v in item.items()}, "ConditionExpression": "attribute_not_exists(account_id) AND attribute_not_exists(transaction_key)"}}
    ])


@app.route("/")
def index():
    if session.get("user_id"):
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(name) < 2 or len(name) > 70 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            flash("Enter a valid name and email address.", "danger")
            return render_template("register.html")
        if len(password) < 10 or len(password) > 128:
            flash("Use a password between 10 and 128 characters.", "danger")
            return render_template("register.html")
        user_id = email  # Normalized email is the Users partition key, enforcing one account per email.
        account_id = "CB" + uuid.uuid4().hex[:12].upper()
        try:
            users_table.put_item(Item={
                "user_id": user_id, "account_id": account_id, "name": name,
                "email": email, "password_hash": generate_password_hash(password),
                "balance": "0.00", "created_at": now_iso(), "status": "ACTIVE"
            }, ConditionExpression="attribute_not_exists(user_id)")
            flash("Account created successfully. Please sign in.", "success")
            return redirect(url_for("login"))
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
                flash("Could not create this account. Please try again.", "danger")
            elif exc.response.get("Error", {}).get("Code") == "ValidationException":
                flash("Database setup is incomplete. Check the README table and index configuration.", "danger")
            else:
                log.exception("Registration failed")
                flash("Registration is temporarily unavailable. Please try again.", "danger")
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        try:
            result = users_table.get_item(Key={"user_id": email}, ConsistentRead=True)
            user = result.get("Item")
            if user and user.get("status") == "ACTIVE" and check_password_hash(user.get("password_hash", ""), password):
                session.clear()
                session["user_id"] = user["user_id"]
                session.permanent = True
                return redirect(url_for("dashboard"))
        except ClientError:
            log.exception("Login query failed")
            flash("Sign-in service is temporarily unavailable. Check the AWS table/index setup.", "danger")
            return render_template("login.html")
        flash("Email or password is incorrect.", "danger")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required
def dashboard():
    user = get_user()
    if not user:
        session.clear()
        return redirect(url_for("login"))
    try:
        result = transactions_table.query(IndexName="user_id-created_at-index", KeyConditionExpression=Key("user_id").eq(user["user_id"]), ScanIndexForward=False, Limit=8)
        recent = result.get("Items", [])
        all_txn = transactions_table.query(IndexName="user_id-created_at-index", KeyConditionExpression=Key("user_id").eq(user["user_id"]), Select="ALL_ATTRIBUTES")
        totals = {"deposits": MONEY("0"), "withdrawals": MONEY("0"), "transfers": MONEY("0")}
        for item in all_txn.get("Items", []):
            typ = item.get("txn_type", "")
            if typ in totals:
                totals[typ] += MONEY(item.get("amount", "0"))
        while all_txn.get("LastEvaluatedKey"):
            all_txn = transactions_table.query(IndexName="user_id-created_at-index", KeyConditionExpression=Key("user_id").eq(user["user_id"]), Select="ALL_ATTRIBUTES", ExclusiveStartKey=all_txn["LastEvaluatedKey"])
            for item in all_txn.get("Items", []):
                typ = item.get("txn_type", "")
                if typ in totals:
                    totals[typ] += MONEY(item.get("amount", "0"))
        return render_template("dashboard.html", user=user, recent=recent, totals=totals)
    except ClientError:
        log.exception("Dashboard query failed")
        flash("Unable to load analytics. Verify DynamoDB indexes in the README.", "danger")
        return render_template("dashboard.html", user=user, recent=[], totals={"deposits": MONEY("0"), "withdrawals": MONEY("0"), "transfers": MONEY("0")})


@app.route("/deposit", methods=["POST"])
@login_required
def deposit():
    user = get_user()
    try:
        amount = money(request.form.get("amount"))
        balance = MONEY(user["balance"])
        new_balance = balance + amount
        # Conditional write prevents a stale balance from overwriting a concurrent update.
        commit_single_transaction(user, "deposits", amount, new_balance, "Cash deposit (demo)", "DEP-" + uuid.uuid4().hex[:8].upper())
        if amount >= MONEY("50000"):
            notify("CloudBank high-value activity alert", f"A demo deposit of INR {amount} was recorded for account {user['account_id']}.")
        flash(f"Demo deposit of ₹{amount:,.2f} completed.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except ClientError:
        log.exception("Deposit failed")
        flash("Deposit could not be completed. Refresh and check the account balance.", "danger")
    return redirect(url_for("dashboard"))


@app.route("/withdraw", methods=["POST"])
@login_required
def withdraw():
    user = get_user()
    try:
        amount = money(request.form.get("amount"))
        balance = MONEY(user["balance"])
        if amount > balance:
            raise ValueError("Insufficient demo balance.")
        new_balance = balance - amount
        commit_single_transaction(user, "withdrawals", amount, new_balance, "Cash withdrawal (demo)", "WDR-" + uuid.uuid4().hex[:8].upper())
        if amount >= MONEY("50000"):
            notify("CloudBank suspicious activity review", f"A high-value demo withdrawal of INR {amount} was recorded for account {user['account_id']}. Please review this training alert.")
        flash(f"Demo withdrawal of ₹{amount:,.2f} completed.", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except ClientError:
        log.exception("Withdrawal failed")
        flash("Withdrawal could not be completed. Refresh and check the account balance.", "danger")
    return redirect(url_for("dashboard"))


@app.route("/transfer", methods=["POST"])
@login_required
def transfer():
    user = get_user()
    try:
        amount = money(request.form.get("amount"))
        recipient_account = request.form.get("recipient", "").strip().upper()
        if recipient_account == user["account_id"]:
            raise ValueError("You cannot transfer to your own account.")
        if not re.fullmatch(r"CB[A-F0-9]{12}", recipient_account):
            raise ValueError("Enter a valid CloudBank demo account number.")
        lookup = users_table.query(IndexName="account-index", KeyConditionExpression=Key("account_id").eq(recipient_account), Limit=1)
        recipient = lookup.get("Items", [None])[0]
        if not recipient or recipient.get("status") != "ACTIVE":
            raise ValueError("Recipient account was not found.")
        sender_balance = MONEY(user["balance"])
        recipient_balance = MONEY(recipient["balance"])
        if amount > sender_balance:
            raise ValueError("Insufficient demo balance.")
        sender_new, recipient_new = sender_balance - amount, recipient_balance + amount
        stamp, txn_id = now_iso(), str(uuid.uuid4())
        sender_key = f"{stamp}#{txn_id}#OUT"
        recipient_key = f"{stamp}#{txn_id}#IN"
        # Both balances and both ledger entries commit atomically or not at all.
        dynamodb.meta.client.transact_write_items(TransactItems=[
            {"Update": {"TableName": USERS_TABLE_NAME, "Key": {"user_id": {"S": user["user_id"]}}, "UpdateExpression": "SET balance = :new", "ConditionExpression": "balance = :old AND balance >= :amount", "ExpressionAttributeValues": {":new": {"S": str(sender_new)}, ":old": {"S": str(sender_balance)}, ":amount": {"S": str(amount)}}}},
            {"Update": {"TableName": USERS_TABLE_NAME, "Key": {"user_id": {"S": recipient["user_id"]}}, "UpdateExpression": "SET balance = :new", "ConditionExpression": "balance = :old", "ExpressionAttributeValues": {":new": {"S": str(recipient_new)}, ":old": {"S": str(recipient_balance)}}}},
            {"Put": {"TableName": TRANSACTIONS_TABLE_NAME, "Item": {"account_id": {"S": user["account_id"]}, "transaction_key": {"S": sender_key}, "transaction_id": {"S": txn_id}, "user_id": {"S": user["user_id"]}, "created_at": {"S": stamp}, "txn_type": {"S": "transfers"}, "amount": {"S": str(amount)}, "balance_after": {"S": str(sender_new)}, "description": {"S": "Transfer sent to " + recipient_account}, "reference": {"S": txn_id}}, "ConditionExpression": "attribute_not_exists(account_id) AND attribute_not_exists(transaction_key)"}},
            {"Put": {"TableName": TRANSACTIONS_TABLE_NAME, "Item": {"account_id": {"S": recipient["account_id"]}, "transaction_key": {"S": recipient_key}, "transaction_id": {"S": txn_id}, "user_id": {"S": recipient["user_id"]}, "created_at": {"S": stamp}, "txn_type": {"S": "transfers"}, "amount": {"S": str(amount)}, "balance_after": {"S": str(recipient_new)}, "description": {"S": "Transfer received from " + user["account_id"]}, "reference": {"S": txn_id}}, "ConditionExpression": "attribute_not_exists(account_id) AND attribute_not_exists(transaction_key)"}}
        ])
        notify("CloudBank transfer alert", f"A demo transfer of INR {amount} was recorded for account {user['account_id']}. Reference: {txn_id}")
        if amount >= MONEY("50000"):
            notify("CloudBank suspicious activity review", f"A high-value demo transfer of INR {amount} was recorded for account {user['account_id']}. Please review this training alert.")
        flash(f"Demo transfer of ₹{amount:,.2f} completed. Reference: {txn_id[:12]}", "success")
    except ValueError as exc:
        flash(str(exc), "danger")
    except ClientError:
        log.exception("Transfer failed")
        flash("Transfer was not completed. No success is shown unless AWS confirms the transaction.", "danger")
    return redirect(url_for("dashboard"))


@app.route("/transactions")
@login_required
def transactions():
    user = get_user()
    try:
        result = transactions_table.query(IndexName="user_id-created_at-index", KeyConditionExpression=Key("user_id").eq(user["user_id"]), ScanIndexForward=False, Limit=100)
        return render_template("transactions.html", user=user, transactions=result.get("Items", []))
    except ClientError:
        log.exception("Transaction history failed")
        flash("Unable to load transaction history. Check the DynamoDB index setup.", "danger")
        return render_template("transactions.html", user=user, transactions=[])


@app.route("/health")
def health():
    # Minimal liveness endpoint; does not disclose AWS credentials or resource data.
    return {"status": "ok", "application": "CloudBank Analytics", "mode": "educational-demo"}, 200


@app.errorhandler(404)
def not_found(_):
    return render_template("error.html", code=404, message="The page you requested could not be found."), 404


@app.errorhandler(500)
def server_error(_):
    return render_template("error.html", code=500, message="Something went wrong. Please try again."), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=False)
