resource "aws_iot_thing" "esp32" {
  name = "netsentinel-esp32"
}

resource "aws_iot_policy" "esp32_publish" {
  name = "netsentinel-esp32-publish"

  policy = jsonencode({
    Version = "2012-10-17"

    Statement = [
      {
        Effect = "Allow"
        Action = [
          "iot:Connect"
        ]
        Resource = "arn:aws:iot:eu-west-3:${data.aws_caller_identity.current.account_id}:client/netsentinel-esp32"
      },
      {
        Effect = "Allow"
        Action = [
          "iot:Publish"
        ]
        Resource = "arn:aws:iot:eu-west-3:${data.aws_caller_identity.current.account_id}:topic/netsentinel/snmp/*"
      }
    ]
  })
}
