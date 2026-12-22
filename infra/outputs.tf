output "url" {
  description = "Dirección del piloto"
  value       = aws_apigatewayv2_stage.default.invoke_url
}

output "clave_acceso" {
  value     = random_password.clave.result
  sensitive = true
}

output "repositorio" {
  value = aws_ecr_repository.api.repository_url
}

output "bucket_fotos" {
  value = aws_s3_bucket.fotos.id
}
