data "aws_caller_identity" "ai_storage" {}

resource "aws_s3_bucket" "ai_storage" {

  bucket = "netsentinel-ai-${data.aws_caller_identity.ai_storage.account_id}-eu-west-3"

  force_destroy = false

  tags = {
    Name        = "NetSentinel AI Storage"
    Project     = "NetSentinel-AI"
    Environment = "dev"
    ManagedBy   = "Terraform"
  }
}



resource "aws_s3_bucket_public_access_block" "ai_storage" {

  bucket = aws_s3_bucket.ai_storage.id

  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}



resource "aws_s3_bucket_server_side_encryption_configuration" "ai_storage" {

  bucket = aws_s3_bucket.ai_storage.id

  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}


resource "aws_s3_bucket_versioning" "ai_storage" {

  bucket = aws_s3_bucket.ai_storage.id

  versioning_configuration {
    status = "Enabled"
  }
}

# Nom du bucket S3

output "ai_bucket_name" {

  description = "Nom du bucket S3 NetSentinel AI"

  value = aws_s3_bucket.ai_storage.bucket
}

output "ai_bucket_arn" {

  description = "ARN du bucket S3 NetSentinel AI"

  value = aws_s3_bucket.ai_storage.arn
}
