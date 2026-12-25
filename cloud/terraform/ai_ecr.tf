resource "aws_ecr_repository" "lambda3" {
  name                 = "netsentinel-anomaly-lambda"
  image_tag_mutability = "IMMUTABLE"
  force_delete         = false
  image_scanning_configuration {
    scan_on_push = true
  }
}
resource "aws_ecr_repository_policy" "lambda3" {
  repository = aws_ecr_repository.lambda3.name
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "LambdaECRImageRetrievalPolicy"
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer"]
    }]
  })
}
output "lambda3_ecr_url" {
  value = aws_ecr_repository.lambda3.repository_url
}
