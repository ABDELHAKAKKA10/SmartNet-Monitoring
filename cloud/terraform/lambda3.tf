variable "lambda3_artifact_versions" {
  type        = map(string)
  description = "S3 VersionId for both trusted models and their SHAP backgrounds"
  validation {
    condition     = alltrue([for k in ["models/isolation_forest_equipements.joblib", "models/isolation_forest_interfaces.joblib", "background/equipements_background.csv", "background/interfaces_background.csv"] : !contains(["", "None", "null"], lookup(var.lambda3_artifact_versions, k, ""))])
    error_message = "Four valid S3 VersionIds are required. Enable bucket versioning first."
  }
}
variable "lambda3_image_tag" {
  type    = string
  default = "v2"
}
data "aws_ecr_image" "lambda3" {
  repository_name = aws_ecr_repository.lambda3.name
  image_tag       = var.lambda3_image_tag
}
resource "aws_vpc_endpoint" "netsentinel_s3" {
  vpc_id            = aws_vpc.netsentinel.id
  service_name      = "com.amazonaws.eu-west-3.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_vpc.netsentinel.main_route_table_id]
  tags              = { Name = "netsentinel-s3-gateway" }
}
resource "aws_iam_role" "lambda3" {
  name = "netsentinel-anomaly-lambda-role"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "lambda.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy_attachment" "lambda3_logs" {
  role       = aws_iam_role.lambda3.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaBasicExecutionRole"
}
resource "aws_iam_role_policy_attachment" "lambda3_vpc" {
  role       = aws_iam_role.lambda3.name
  policy_arn = "arn:aws:iam::aws:policy/service-role/AWSLambdaVPCAccessExecutionRole"
}
resource "aws_iam_role_policy" "lambda3_data" {
  name = "netsentinel-anomaly-data-read"
  role = aws_iam_role.lambda3.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = ["secretsmanager:GetSecretValue"], Resource = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn },
      { Effect = "Allow", Action = ["s3:GetObjectVersion"], Resource = [for k in keys(var.lambda3_artifact_versions) : "${aws_s3_bucket.ai_storage.arn}/${k}"] }
    ]
  })
}
resource "aws_cloudwatch_log_group" "lambda3" {
  name              = "/aws/lambda/netsentinel-anomaly-detector"
  retention_in_days = 7
}
resource "aws_lambda_function" "lambda3" {
  function_name = "netsentinel-anomaly-detector"
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.lambda3.repository_url}@${data.aws_ecr_image.lambda3.image_digest}"
  architectures = ["x86_64"]
  role          = aws_iam_role.lambda3.arn
  memory_size   = 2048
  timeout       = 180
  vpc_config {
    subnet_ids         = [aws_subnet.netsentinel_private_a.id, aws_subnet.netsentinel_private_b.id]
    security_group_ids = [aws_security_group.netsentinel_lambda.id]
  }
  environment {
    variables = {
      DB_HOST           = aws_db_instance.netsentinel_postgres.address
      DB_PORT           = "5432"
      DB_NAME           = "netsentinel"
      DB_SECRET_ARN     = aws_db_instance.netsentinel_postgres.master_user_secret[0].secret_arn
      AI_BUCKET         = aws_s3_bucket.ai_storage.bucket
      ARTIFACT_VERSIONS = jsonencode(var.lambda3_artifact_versions)
    }
  }
  depends_on = [aws_ecr_repository_policy.lambda3, aws_iam_role_policy_attachment.lambda3_logs, aws_iam_role_policy_attachment.lambda3_vpc, aws_iam_role_policy.lambda3_data, aws_cloudwatch_log_group.lambda3, aws_vpc_endpoint.netsentinel_s3, aws_vpc_endpoint.netsentinel_secrets]
}
output "lambda3_name" {
  value = aws_lambda_function.lambda3.function_name
}
