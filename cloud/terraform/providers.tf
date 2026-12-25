provider "aws" {
  region  = "eu-west-3"
  profile = "terraform-iot"

  default_tags {
    tags = {
      Project     = "NetSentinel-AI"
      Environment = "dev"
      ManagedBy   = "Terraform"
    }
  }
}