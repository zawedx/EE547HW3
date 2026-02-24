# EE 547 Homework 3

Author: Wei Zhou
Student ID: 8173878380

## Contents

README.md
q1/
├── arxiv_server.py
├── Dockerfile
└── sample_data/
    └── papers.json
q2/
├── train_embeddings.py
├── Dockerfile
└── requirements.txt
q3/
├── aws_inspector.py
└── requirements.txt

### q3/
Approach to Error Handling and Permission Failures:
We wrap all Boto3 API calls in `try-except` blocks. If the provided AWS credentials lack permissions for a specific action, the script will not crash. Instead, it catches the `ClientError`, logs a `[WARNING]` message to the console, skips that specific resource enumeration, and gracefully continues collecting data for other accessible resources. Furthermore, network timeouts are handled natively by configuring the Boto3 client to retry exactly once before moving on.

Assumptions about AWS Account Configuration:
We assume that valid AWS credentials have been pre-configured on the host environment prior to execution, either through the AWS CLI (`aws configure` storing keys in `~/.aws/credentials`) or exported as standard environment variables (`AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`). We also assume that a target AWS region is available—either provided explicitly via the `--region` command-line argument or set as the default in the user's local AWS configuration.