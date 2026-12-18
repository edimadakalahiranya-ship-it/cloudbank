# CloudBank Analytics

A cloud-hosted **educational banking simulation** built with Python Flask, Amazon EC2, Amazon DynamoDB, IAM instance roles and Amazon SNS. It demonstrates account registration and login, demo deposits/withdrawals/transfers, transaction history, basic analytics and event notifications.

> **Important:** This is a college learning project, not a real bank or payment application. It does not connect to payment rails, process real money, meet banking/regulatory certification requirements, or provide production-grade fraud detection. Use test data only. Do not enter real banking credentials or sensitive personal information.

## 1. Features

- Register a demo account with a generated `CB...` account number.
- Password hashing with Werkzeug; passwords are never stored in plaintext.
- Login/logout with server-side signed Flask session cookies, HTTP-only and SameSite settings, and a configurable secure-cookie option.
- Demo deposits and withdrawals with balance checks.
- Demo account-to-account transfers. Both account balances and both transaction ledger entries are committed together using DynamoDB `TransactWriteItems`.
- Transaction history and a dashboard with deposit, withdrawal and transfer totals.
- SNS notifications for transfers and configurable-in-code high-value activity alerts (threshold: ₹50,000).
- AWS access through the EC2 instance profile. No access keys or secret keys are stored in the source code.
- Responsive HTML interface. CSS and JavaScript are embedded in `templates/base.html`; no static directory is used.

## 2. Exact AWS resource inventory

Create the following resources with these exact names. If you change a name, set the matching environment variable on EC2.

### DynamoDB: exactly 2 tables

| Table | Primary key | Indexes | Purpose |
|---|---|---|---|
| `CloudBank-Users` | Partition key: `user_id` (String); no sort key | GSI `account-index`: partition key `account_id` (String); no sort key; projection `ALL` | User profile, email, password hash, demo account number, balance and status. `user_id` is the normalized email address, making it unique at the table-key level. |
| `CloudBank-Transactions` | Partition key: `account_id` (String); sort key: `transaction_key` (String) | GSI `user_id-created_at-index`: partition key `user_id` (String), sort key `created_at` (String); projection `ALL` | Append-only transaction ledger and efficient per-user history/analytics queries. |

The transaction sort key is an ISO-8601 UTC timestamp followed by a unique transaction ID and, for transfer legs, `#OUT` or `#IN`. `created_at` is an ISO-8601 UTC string. Amounts and balances are stored as decimal strings to avoid binary floating-point arithmetic in the backend.

### SNS: exactly 1 topic

| Topic name | Type | Purpose |
|---|---|---|
| `CloudBank-Alerts` | Standard | Transfer notifications and high-value activity review alerts. Subscribe a test email address and confirm the subscription. |

Copy the topic ARN and set it as `SNS_TOPIC_ARN`. SNS is optional during initial local UI development; if it is not configured, the app logs that notification delivery is skipped. For the AWS project demonstration, configure it and confirm the email subscription.

### IAM: one EC2 instance role

Create role **`CloudBank-EC2-Role`**, trusted entity **AWS service → EC2**, and attach a custom policy named **`CloudBank-DynamoDB-SNS-Policy`**. This is an instance role, not an IAM user. Attach the role to the EC2 instance through **Actions → Security → Modify IAM role**.

Replace `<ACCOUNT_ID>` and `<REGION>` with your account ID and chosen region in the policy below. The policy deliberately limits table and topic access to the resources used by this app.

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "CloudBankTableOperations",
      "Effect": "Allow",
      "Action": [
        "dynamodb:GetItem",
        "dynamodb:PutItem",
        "dynamodb:UpdateItem",
        "dynamodb:Query",
        "dynamodb:TransactWriteItems",
        "dynamodb:DescribeTable"
      ],
      "Resource": [
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CloudBank-Users",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CloudBank-Users/index/*",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CloudBank-Transactions",
        "arn:aws:dynamodb:<REGION>:<ACCOUNT_ID>:table/CloudBank-Transactions/index/*"
      ]
    },
    {
      "Sid": "PublishCloudBankAlerts",
      "Effect": "Allow",
      "Action": "sns:Publish",
      "Resource": "arn:aws:sns:<REGION>:<ACCOUNT_ID>:CloudBank-Alerts"
    }
  ]
}
```

No access-key permissions are required. The app uses the EC2 instance profile through the standard boto3 credential provider chain. Do not create or paste IAM user access keys into `app.py`.

## 3. Folder structure

```text
CloudBank/
├── app.py
├── requirements.txt
├── README.md
└── templates/
    ├── base.html
    ├── index.html
    ├── register.html
    ├── login.html
    ├── dashboard.html
    ├── transactions.html
    └── error.html
```

There is one backend Python file. All page markup is under `templates/`. Shared CSS and the small form interaction script are inline in `base.html`. There are no static, CSS, JavaScript, image or infrastructure folders.

## 4. Manual AWS setup

Choose one AWS region and use it consistently. The default in the application is `ap-south-1` (Mumbai); change `AWS_REGION` if your lab environment uses another region.

### A. Create the DynamoDB tables

1. Open AWS Management Console → **DynamoDB → Tables → Create table**.
2. Create `CloudBank-Users` with partition key `user_id`, type **String**, and no sort key.
3. After creation, open **Indexes → Create index**. Create GSI `account-index` with partition key `account_id` (String), no sort key, and projection **All**. Wait until the index is **Active**.
4. Create `CloudBank-Transactions` with partition key `account_id` (String) and sort key `transaction_key` (String).
5. Create GSI `user_id-created_at-index` with partition key `user_id` (String), sort key `created_at` (String), and projection **All**. Wait until it is **Active**.
6. Use on-demand capacity for a small class demonstration. Do not manually add attributes: DynamoDB is schemaless apart from the key attributes and index keys.

### B. Create SNS topic and email subscription

1. Open **Amazon SNS → Topics → Create topic**.
2. Select **Standard**, name it `CloudBank-Alerts`, and create it.
3. Copy the topic ARN exactly.
4. Open the topic → **Create subscription** → protocol **Email** → enter a test email address.
5. Open the confirmation email and click **Confirm subscription**. Until confirmed, email alerts will not arrive.

### C. Create the EC2 IAM role

1. Open **IAM → Roles → Create role**.
2. Trusted entity type: **AWS service**; use case: **EC2**.
3. Create the custom policy using the JSON in the IAM section above. Replace account ID and region placeholders.
4. Attach the policy to role `CloudBank-EC2-Role` and create the role.
5. Do not create access keys. Attach this role to the EC2 instance after launching it.

### D. Launch EC2

1. Open **EC2 → Instances → Launch instances**.
2. Name: `CloudBank-App-Server`.
3. Select **Amazon Linux 2023** (64-bit x86 or the architecture supported by your chosen instance type).
4. For a short classroom demo, choose an eligible small instance type allowed by your lab. Check your lab's allowed instance types and pricing before launching.
5. Create/select a key pair only if you will connect by SSH. Keep the downloaded private key private.
6. Create a security group with inbound **SSH TCP 22** restricted to your own current public IP, and **HTTP TCP 80** from the sources required for your demonstration. Avoid exposing SSH to `0.0.0.0/0`. If you temporarily use port 5000 for testing, restrict its source to your own IP and remove that rule after testing. The production-style Gunicorn deployment below listens locally and uses Nginx on port 80.
7. Launch the instance. In **Actions → Security → Modify IAM role**, attach `CloudBank-EC2-Role`.
8. Allocate/associate an Elastic IP only if your assignment needs a stable public address; it may incur charges when allocated but not associated or otherwise under some conditions. Check the current AWS pricing page.

## 5. Local installation and execution

Requirements: Python 3.10+, pip, an AWS account/role with the stated permissions, and the two DynamoDB tables plus SNS topic if you want full AWS-backed functionality.

From the `CloudBank` project directory:

```bash
python -m venv .venv
```

Windows PowerShell:

```powershell
.venv\Scripts\Activate.ps1
```

Linux/macOS:

```bash
source .venv/bin/activate
```

Install packages:

```bash
pip install -r requirements.txt
```

Set environment variables. Never put AWS credentials in source code.

Windows PowerShell (local development only; use a secure random secret):

```powershell
$env:FLASK_SECRET_KEY = "replace-with-a-long-random-secret"
$env:AWS_REGION = "ap-south-1"
$env:SNS_TOPIC_ARN = "arn:aws:sns:ap-south-1:YOUR_ACCOUNT_ID:CloudBank-Alerts"
python app.py
```

Linux/macOS:

```bash
export FLASK_SECRET_KEY="replace-with-a-long-random-secret"
export AWS_REGION="ap-south-1"
export SNS_TOPIC_ARN="arn:aws:sns:ap-south-1:YOUR_ACCOUNT_ID:CloudBank-Alerts"
python app.py
```

For local AWS access, use an approved lab role/profile or AWS IAM Identity Center login. Do not create long-lived access keys just for this project. Open `http://127.0.0.1:5000` in your browser. If you only want to preview the interface, the AWS tables still need to exist for registration and login to work.

## 6. EC2 deployment (Amazon Linux 2023)

Connect to the instance using EC2 Instance Connect or SSH. The example below assumes the project files have been uploaded to `/home/ec2-user/CloudBank` (for example, using `scp`).

```bash
sudo dnf update -y
sudo dnf install -y python3 python3-pip nginx
cd /home/ec2-user/CloudBank
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt
```

Create a long random Flask secret and store it in a root-readable environment file. Do not commit this file to GitHub:

```bash
sudo install -m 600 /dev/null /etc/cloudbank.env
sudo nano /etc/cloudbank.env
```

Add the following lines, replacing values:

```text
FLASK_SECRET_KEY=replace-with-a-long-random-secret
AWS_REGION=ap-south-1
USERS_TABLE=CloudBank-Users
TRANSACTIONS_TABLE=CloudBank-Transactions
SNS_TOPIC_ARN=arn:aws:sns:ap-south-1:YOUR_ACCOUNT_ID:CloudBank-Alerts
COOKIE_SECURE=true
```

Create a systemd service:

```bash
sudo nano /etc/systemd/system/cloudbank.service
```

Paste (update the username/path if you installed elsewhere):

```ini
[Unit]
Description=CloudBank Flask application
After=network-online.target
Wants=network-online.target

[Service]
User=ec2-user
Group=ec2-user
WorkingDirectory=/home/ec2-user/CloudBank
EnvironmentFile=/etc/cloudbank.env
ExecStart=/home/ec2-user/CloudBank/.venv/bin/gunicorn --workers 2 --bind 127.0.0.1:8000 --timeout 60 app:app
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Configure Nginx as a reverse proxy:

```bash
sudo nano /etc/nginx/conf.d/cloudbank.conf
```

```nginx
server {
    listen 80;
    server_name _;
    client_max_body_size 1m;
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

Start services:

```bash
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl daemon-reload
sudo systemctl enable --now cloudbank
sudo systemctl status cloudbank
```

Open `http://EC2_PUBLIC_IP` in a browser. `COOKIE_SECURE=true` assumes HTTPS is enabled. For a plain-HTTP classroom test only, set it to `false`; switch it back to `true` when HTTPS is configured. Do not treat plain HTTP as suitable for real credentials.

View logs:

```bash
sudo journalctl -u cloudbank -f
sudo tail -f /var/log/nginx/error.log
```

The application uses the EC2 role automatically. If AWS calls return `AccessDenied`, verify the instance role, policy resource ARNs, region, table names and index names. If DynamoDB returns `ResourceNotFoundException` or a validation error, check that the named table/index is active and matches the exact key schema above.

## 7. Environment variables

| Variable | Required | Default / purpose |
|---|---|---|
| `FLASK_SECRET_KEY` | Yes | Strong random secret for signing sessions. App refuses to start if missing. |
| `AWS_REGION` | Recommended | `ap-south-1`; must match all resources. |
| `USERS_TABLE` | No | `CloudBank-Users` |
| `TRANSACTIONS_TABLE` | No | `CloudBank-Transactions` |
| `SNS_TOPIC_ARN` | For alerts | Full ARN of `CloudBank-Alerts`. Empty means notifications are skipped. |
| `COOKIE_SECURE` | No | `false` by default for local HTTP. Set `true` when served over HTTPS. |
| `PORT` | No | `5000` for direct `python app.py` run. Gunicorn deployment binds to `127.0.0.1:8000`. |

## 8. Testing checklist

1. Register a new test user and confirm the record appears in `CloudBank-Users`.
2. Register the same email again; it should be rejected by the DynamoDB conditional write.
3. Sign in and sign out.
4. Deposit a small demo amount; verify balance and ledger entry.
5. Withdraw less than the available demo balance.
6. Try to withdraw more than the balance; the app should reject it.
7. Register a second test user. Copy their account number and make a transfer between the two accounts.
8. Verify both balances and both ledger entries. A transfer uses one DynamoDB transaction so the two balances and ledger records succeed or fail together.
9. Check transaction history and dashboard totals for both users.
10. Make a test transfer and verify the SNS email after the subscription is confirmed. Test a transaction at or above ₹50,000 to exercise the high-value review alert.
11. Check that an unauthenticated visitor is redirected to sign in when opening `/dashboard` or `/transactions`.
12. Check `/health` for the application liveness response.

## 9. Known educational limitations

- This is not production banking software. It has no real payment integration, KYC, OTP/MFA, regulatory controls, dispute handling, audit-grade immutable ledger, professional fraud engine or independent security review.
- The dashboard analytics query the user's transaction GSI and are suitable only for small demonstration datasets. Production analytics should use a separate analytics architecture and pagination/aggregation strategy.
- A deposit or withdrawal uses a DynamoDB transaction to update the balance and write its ledger record atomically. Transfers update both accounts and write both ledger entries atomically. Concurrent modifications are guarded by conditional balance checks; a conflict should be retried by the user after refreshing.
- SNS alert delivery is asynchronous and depends on a confirmed subscription and correct IAM permissions.
- For a public deployment, configure HTTPS, CSRF protection, rate limiting, monitoring, secure secret rotation, backups, and a formal threat model before any use beyond a classroom demonstration.

## 10. GitHub submission reminder

Commit only source files and documentation. Do **not** commit `.venv/`, private keys, environment files, AWS credentials, real customer data, or passwords. Add a `.gitignore` before pushing if desired; it is optional and is not required by this project's runtime structure.
