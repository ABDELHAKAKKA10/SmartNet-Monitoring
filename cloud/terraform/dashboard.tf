# ==========================================================
# SECRET DE L'UTILISATEUR POSTGRESQL DU DASHBOARD
# ==========================================================

resource "aws_secretsmanager_secret" "dashboard_db" {

  name = "netsentinel-dashboard-db"

  description = "Identifiants PostgreSQL en lecture seule pour Lambda4"

  recovery_window_in_days = 7

  tags = {
    Name = "NetSentinel Dashboard DB Secret"
  }
}


# ==========================================================
# ACCES AU SECRET POUR LA CREATION DU COMPTE PAR LA MIGRATION
# ==========================================================

resource "aws_iam_role_policy" "dashboard_reader_bootstrap" {

  name = "netsentinel-dashboard-reader-bootstrap"

  role = aws_iam_role.telemetry_lambda.id

  policy = jsonencode({

    Version = "2012-10-17"

    Statement = [{

      Effect = "Allow"

      Action = [
        "secretsmanager:GetSecretValue"
      ]

      Resource = aws_secretsmanager_secret.dashboard_db.arn

    }]

  })

}


# ==========================================================
# OUTPUT
# ==========================================================

output "dashboard_db_secret_arn" {

  value = aws_secretsmanager_secret.dashboard_db.arn

}
# ==========================================================
# ROLE IAM DE LAMBDA4
# ==========================================================

resource "aws_iam_role" "dashboard_lambda" {

  name = "netsentinel-dashboard-lambda-role"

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


# ==========================================================
# PERMISSIONS CLOUDWATCH
# ==========================================================

resource "aws_iam_role_policy_attachment" "dashboard_lambda_logs" {

  role = aws_iam_role.dashboard_lambda.name

  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"

}


# ==========================================================
# PERMISSIONS VPC
# ==========================================================

resource "aws_iam_role_policy_attachment" "dashboard_lambda_vpc" {

  role = aws_iam_role.dashboard_lambda.name

  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"

}


# ==========================================================
# ACCES AU SECRET POSTGRESQL EN LECTURE SEULE
# ==========================================================

resource "aws_iam_role_policy" "dashboard_lambda_secret" {

  name = "netsentinel-dashboard-secret-read"

  role = aws_iam_role.dashboard_lambda.id

  policy = jsonencode({

    Version = "2012-10-17"

    Statement = [{

      Effect = "Allow"

      Action = [
        "secretsmanager:GetSecretValue"
      ]

      Resource = aws_secretsmanager_secret.dashboard_db.arn

    }]

  })

}


# ==========================================================
# CLOUDWATCH LOG GROUP
# ==========================================================

resource "aws_cloudwatch_log_group" "dashboard_lambda" {

  name = "/aws/lambda/netsentinel-dashboard-reader"

  retention_in_days = 7

}


# ==========================================================
# LAMBDA4 : RECUPERATION DES DONNEES
# ==========================================================

resource "aws_lambda_function" "dashboard_reader" {

  function_name = "netsentinel-dashboard-reader"

  filename = "${path.module}/../lambda4/lambda4.zip"

  source_code_hash = filebase64sha256(
    "${path.module}/../lambda4/lambda4.zip"
  )

  handler = "lambda_handler.lambda_handler"

  runtime = "python3.13"

  architectures = ["x86_64"]

  role = aws_iam_role.dashboard_lambda.arn

  memory_size = 256

  timeout = 30


  # --------------------------------------------------------
  # CONFIGURATION VPC
  # --------------------------------------------------------

  vpc_config {

    subnet_ids = [

      aws_subnet.netsentinel_private_a.id,

      aws_subnet.netsentinel_private_b.id

    ]

    security_group_ids = [

      aws_security_group.netsentinel_lambda.id

    ]

  }


  # --------------------------------------------------------
  # VARIABLES D'ENVIRONNEMENT
  # --------------------------------------------------------

  environment {

    variables = {

      DB_HOST = aws_db_instance.netsentinel_postgres.address

      DB_PORT = "5432"

      DB_NAME = "netsentinel"

      DB_SECRET_ARN = aws_secretsmanager_secret.dashboard_db.arn

    }

  }


  # --------------------------------------------------------
  # DEPENDANCES
  # --------------------------------------------------------

  depends_on = [

    aws_iam_role_policy_attachment.dashboard_lambda_logs,

    aws_iam_role_policy_attachment.dashboard_lambda_vpc,

    aws_iam_role_policy.dashboard_lambda_secret,

    aws_cloudwatch_log_group.dashboard_lambda,

    aws_vpc_endpoint.netsentinel_secrets,

    aws_vpc_security_group_ingress_rule.netsentinel_db_from_lambda

  ]

}


# ==========================================================
# OUTPUTS
# ==========================================================

output "dashboard_lambda_name" {

  value = aws_lambda_function.dashboard_reader.function_name

}


output "dashboard_lambda_arn" {

  value = aws_lambda_function.dashboard_reader.arn

}
