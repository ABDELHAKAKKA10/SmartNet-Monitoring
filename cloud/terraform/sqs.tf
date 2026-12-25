# ==========================================
# Dead-Letter Queue
# ==========================================

resource "aws_sqs_queue" "anomaly_dlq" {

  name = "netsentinel-anomaly-dlq"

  message_retention_seconds = 1209600

  sqs_managed_sse_enabled = true

  tags = {
    Name = "NetSentinel Anomaly DLQ"
  }
}


# ==========================================
# File SQS principale
# ==========================================

resource "aws_sqs_queue" "anomaly_queue" {

  name = "netsentinel-anomaly-queue"

  visibility_timeout_seconds = 1080

  message_retention_seconds = 345600

  receive_wait_time_seconds = 20

  sqs_managed_sse_enabled = true

  redrive_policy = jsonencode({

    deadLetterTargetArn = aws_sqs_queue.anomaly_dlq.arn

    maxReceiveCount = 5

  })

  tags = {
    Name = "NetSentinel Anomaly Queue"
  }
}


# ==========================================
# Security Group du VPC Endpoint SQS
# ==========================================

resource "aws_security_group" "netsentinel_sqs_endpoint" {

  name = "netsentinel-sqs-endpoint-sg"

  description = "Acces prive a Amazon SQS"

  vpc_id = aws_vpc.netsentinel.id

  tags = {
    Name = "netsentinel-sqs-endpoint-sg"
  }
}


# ==========================================
# Autorisation HTTPS depuis les Lambda
# ==========================================

resource "aws_vpc_security_group_ingress_rule" "netsentinel_sqs_from_lambda" {

  security_group_id = aws_security_group.netsentinel_sqs_endpoint.id

  referenced_security_group_id = aws_security_group.netsentinel_lambda.id

  ip_protocol = "tcp"

  from_port = 443

  to_port = 443

  description = "HTTPS vers SQS depuis Lambda"
}


# ==========================================
# VPC Endpoint Amazon SQS
# ==========================================

resource "aws_vpc_endpoint" "netsentinel_sqs" {

  vpc_id = aws_vpc.netsentinel.id

  service_name = "com.amazonaws.eu-west-3.sqs"

  vpc_endpoint_type = "Interface"

  private_dns_enabled = true

  subnet_ids = [
    aws_subnet.netsentinel_private_a.id
  ]

  security_group_ids = [
    aws_security_group.netsentinel_sqs_endpoint.id
  ]

  tags = {
    Name = "netsentinel-sqs-endpoint"
  }
}


# ==========================================
# Permission IAM de Lambda1 : Producteur
# ==========================================

resource "aws_iam_role_policy" "telemetry_lambda_sqs" {

  name = "netsentinel-sqs-producer"

  role = aws_iam_role.telemetry_lambda.id

  policy = jsonencode({

    Version = "2012-10-17"

    Statement = [

      {
        Effect = "Allow"

        Action = [
          "sqs:SendMessage"
        ]

        Resource = aws_sqs_queue.anomaly_queue.arn
      }

    ]

  })
}


# ==========================================
# Permission IAM de Lambda3 : Consommateur
# ==========================================

resource "aws_iam_role_policy" "lambda3_sqs" {

  name = "netsentinel-sqs-consumer"

  role = aws_iam_role.lambda3.id

  policy = jsonencode({

    Version = "2012-10-17"

    Statement = [

      {
        Effect = "Allow"

        Action = [
          "sqs:ReceiveMessage",
          "sqs:DeleteMessage",
          "sqs:GetQueueAttributes"
        ]

        Resource = aws_sqs_queue.anomaly_queue.arn
      }

    ]

  })
}


# ==========================================
# Outputs
# ==========================================

output "anomaly_queue_url" {

  value = aws_sqs_queue.anomaly_queue.url
}


output "anomaly_queue_arn" {

  value = aws_sqs_queue.anomaly_queue.arn
}


output "anomaly_dlq_url" {

  value = aws_sqs_queue.anomaly_dlq.url
}
# ==========================================================
# EVENT SOURCE MAPPING : AMAZON SQS VERS LAMBDA3
# ==========================================================

resource "aws_lambda_event_source_mapping" "anomaly_sqs_trigger" {

  event_source_arn = aws_sqs_queue.anomaly_queue.arn

  function_name = aws_lambda_function.lambda3.arn

  enabled = true

  batch_size = 1

  maximum_batching_window_in_seconds = 0

  scaling_config {

    maximum_concurrency = 5

  }

  depends_on = [

    aws_iam_role_policy.lambda3_sqs

  ]

}
