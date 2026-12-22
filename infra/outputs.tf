output "url" {
  description = "Dirección del piloto"
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "clave_acceso" {
  value     = random_password.clave.result
  sensitive = true
}

output "bucket_fotos" {
  value = aws_s3_bucket.fotos.id
}
