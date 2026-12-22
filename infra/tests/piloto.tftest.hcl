# Simula el despliegue sin tocar AWS:  terraform -chdir=infra init -backend=false; terraform -chdir=infra test
mock_provider "aws" {
  mock_resource "aws_iam_role" { defaults = { arn = "arn:aws:iam::111122223333:role/x" } }
  mock_resource "aws_lambda_function" { defaults = { arn = "arn:aws:lambda:us-east-1:111122223333:function:x", invoke_arn = "arn:aws:apigateway:us-east-1:lambda:path/2015-03-31/functions/x/invocations" } }
  mock_resource "aws_s3_bucket" { defaults = { arn = "arn:aws:s3:::x" } }
  mock_resource "aws_dynamodb_table" { defaults = { arn = "arn:aws:dynamodb:us-east-1:111122223333:table/x" } }
  mock_resource "aws_cloudwatch_log_group" { defaults = { arn = "arn:aws:logs:us-east-1:111122223333:log-group:x" } }
  mock_resource "aws_apigatewayv2_api" { defaults = { execution_arn = "arn:aws:execute-api:us-east-1:111122223333:abc" } }
}
variables {
  cuenta_aws     = "111122223333"
  correo_alertas = "a@ejemplo.com"
  imagen         = "111122223333.dkr.ecr.us-east-1.amazonaws.com/visionqc-piloto:t"
}
run "crea_todo_sin_errores" {
  command = apply
  assert {
    condition     = length(random_password.clave.result) == 20
    error_message = "La clave de acceso debe tener 20 caracteres."
  }
}
