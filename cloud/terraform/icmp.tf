resource "aws_iot_thing" "icmp" {
  name = "netsentinel-icmp"
}

resource "aws_iot_policy" "icmp_publish" {
  name = "netsentinel-icmp-publish"

  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["iot:Connect"]
        Resource = "arn:aws:iot:eu-west-3:${data.aws_caller_identity.current.account_id}:client/netsentinel-icmp"
      },
      {
        Effect   = "Allow"
        Action   = ["iot:Publish"]
        Resource = "arn:aws:iot:eu-west-3:${data.aws_caller_identity.current.account_id}:topic/netsentinel/icmp/*"
      }
    ]
  })
}
