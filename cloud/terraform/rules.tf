resource "aws_iot_topic_rule" "snmp_to_lambda" {
  name        = "netsentinel_snmp_rule"
  description = "SNMP ESP32 Wokwi vers Lambda commune NetSentinel"
  enabled     = true
  sql_version = "2016-03-23"
  sql         = "SELECT *, topic() AS mqtt_topic FROM 'netsentinel/snmp/+'"

  lambda {
    function_arn = aws_lambda_function.telemetry_processor.arn
  }
}

resource "aws_iot_topic_rule" "icmp_to_lambda" {
  name        = "netsentinel_icmp_rule"
  description = "ICMP collecteur Python vers Lambda commune NetSentinel"
  enabled     = true
  sql_version = "2016-03-23"
  sql         = "SELECT *, topic() AS mqtt_topic FROM 'netsentinel/icmp/+'"

  lambda {
    function_arn = aws_lambda_function.telemetry_processor.arn
  }
}

resource "aws_lambda_permission" "iot_snmp" {
  statement_id   = "AllowNetSentinelSnmpIoTRule"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.telemetry_processor.function_name
  principal      = "iot.amazonaws.com"
  source_arn     = aws_iot_topic_rule.snmp_to_lambda.arn
  source_account = data.aws_caller_identity.current.account_id
}

resource "aws_lambda_permission" "iot_icmp" {
  statement_id   = "AllowNetSentinelIcmpIoTRule"
  action         = "lambda:InvokeFunction"
  function_name  = aws_lambda_function.telemetry_processor.function_name
  principal      = "iot.amazonaws.com"
  source_arn     = aws_iot_topic_rule.icmp_to_lambda.arn
  source_account = data.aws_caller_identity.current.account_id
}
