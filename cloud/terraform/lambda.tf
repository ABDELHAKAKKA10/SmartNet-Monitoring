# ROLE IAM DE LAMBDA1
resource "aws_iam_role" "telemetry_lambda" {

  name = "netsentinel-telemetry-lambda-role"

  assume_role_policy = jsonencode({

    Version = "2012-10-17"

    Statement = [{

      Effect = "Allow"

      Action = "sts:AssumeRole"

      Principal = {
        Service = "lambda.amazonaws.com"
      }

    }]

  })
}


# PERMISSIONS CLOUDWATCH
resource "aws_iam_role_policy_attachment" "telemetry_lambda_logs" {

  role = aws_iam_role.telemetry_lambda.name

  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}


# PERMISSIONS VPC
resource "aws_iam_role_policy_attachment" "telemetry_lambda_vpc" {

  role = aws_iam_role.telemetry_lambda.name

  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}

# ACCES AU SECRET AMAZON RDS
resource "aws_iam_role_policy" "telemetry_lambda_db_secret" {

  name = "netsentinel-read-rds-secret"

  role = aws_iam_role.telemetry_lambda.id

  policy = jsonencode({

    Version = "2012-10-17"

    Statement = [{

      Effect = "Allow"

      Action = [
        "secretsmanager:GetSecretValue"
      ]

      Resource = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn

    }]

  })
}


# CLOUDWATCH LOG GROUP DE LAMBDA1
resource "aws_cloudwatch_log_group" "telemetry_lambda" {

  name = "/aws/lambda/netsentinel-telemetry-processor"

  retention_in_days = 7
}


# LAMBDA1 : STOCKAGE ET PRODUCTEUR AMAZON SQS
resource "aws_lambda_function" "telemetry_processor" {

  function_name = "netsentinel-telemetry-processor"

  filename = "${path.module}/../lambda/lambda_function.zip"

  source_code_hash = filebase64sha256(
    "${path.module}/../lambda/lambda_function.zip"
  )

  handler = "lambda_function.lambda_handler"

  runtime = "python3.13"

  architectures = ["x86_64"]

  role = aws_iam_role.telemetry_lambda.arn

  memory_size = 256

  timeout = 30

  reserved_concurrent_executions = -1


  # Configuration VPC
  vpc_config {

    subnet_ids = [
      aws_subnet.netsentinel_private_a.id,
      aws_subnet.netsentinel_private_b.id
    ]

    security_group_ids = [
      aws_security_group.netsentinel_lambda.id
    ]

  }


  # Variables d'environnement
  environment {

    variables = {

      DB_HOST = aws_db_instance.netsentinel_postgres.address

      DB_PORT = "5432"

      DB_NAME = "netsentinel"

      DB_SECRET_ARN = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn

      ANALYSIS_QUEUE_URL = aws_sqs_queue.anomaly_queue.url

    }

  }


  # Dependances
  depends_on = [

    aws_iam_role_policy_attachment.telemetry_lambda_logs,

    aws_iam_role_policy_attachment.telemetry_lambda_vpc,

    aws_iam_role_policy.telemetry_lambda_db_secret,

    aws_iam_role_policy.telemetry_lambda_sqs,

    aws_cloudwatch_log_group.telemetry_lambda,

    aws_vpc_endpoint.netsentinel_secrets,

    aws_vpc_endpoint.netsentinel_sqs,

    aws_vpc_security_group_ingress_rule.netsentinel_db_from_lambda,

    aws_vpc_security_group_ingress_rule.netsentinel_sqs_from_lambda

  ]

}


# LAMBDA DE MIGRATION POSTGRESQL
resource "aws_lambda_function" "netsentinel_db_migration" {

  function_name = "netsentinel-db-migration"

  filename = "${path.module}/../lambda/lambda_function.zip"

  source_code_hash = filebase64sha256(
    "${path.module}/../lambda/lambda_function.zip"
  )

  handler = "db_migration.lambda_handler"

  runtime = "python3.13"

  architectures = ["x86_64"]

  role = aws_iam_role.telemetry_lambda.arn

  memory_size = 256

  timeout = 60


  # Configuration VPC
  vpc_config {

    subnet_ids = [
      aws_subnet.netsentinel_private_a.id,
      aws_subnet.netsentinel_private_b.id
    ]

    security_group_ids = [
      aws_security_group.netsentinel_lambda.id
    ]

  }


  # Variables d'environnement

  environment {

    variables = {

      DB_HOST = aws_db_instance.netsentinel_postgres.address

      DB_PORT = "5432"

      DB_NAME = "netsentinel"

      DB_SECRET_ARN = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn

      DASHBOARD_SECRET_ARN = aws_secretsmanager_secret.dashboard_db.arn

    }

  }


  # Dependances
  depends_on = [

    aws_iam_role_policy_attachment.telemetry_lambda_logs,

    aws_iam_role_policy_attachment.telemetry_lambda_vpc,

    aws_iam_role_policy.telemetry_lambda_db_secret,

    aws_iam_role_policy.dashboard_reader_bootstrap,

    aws_vpc_endpoint.netsentinel_secrets,

    aws_vpc_security_group_ingress_rule.netsentinel_db_from_lambda

  ]

}