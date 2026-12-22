# Piloto VisionQC: API Gateway -> Lambda (imagen Docker) -> S3 + DynamoDB, con alerta de gasto.
terraform {
  required_version = ">= 1.6"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.6" }
  }
  # Piloto: el estado queda en tu PC. Contiene la clave de acceso: no lo subas a git ni lo compartas.
}

provider "aws" {
  region              = var.region
  allowed_account_ids = [var.cuenta_aws] # evita desplegar en la cuenta equivocada
  default_tags {
    tags = { Proyecto = "visionqc", Entorno = "piloto" }
  }
}

locals {
  nombre = "visionqc-piloto"
}

# --- Imagen de la API ---------------------------------------------------------------------------
resource "aws_ecr_repository" "api" {
  name                 = local.nombre
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
  image_scanning_configuration {
    scan_on_push = true
  }
}

resource "aws_ecr_lifecycle_policy" "api" {
  repository = aws_ecr_repository.api.name
  policy = jsonencode({
    rules = [{
      rulePriority = 1
      description  = "Conservar solo las 3 imagenes mas recientes"
      selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 3 }
      action       = { type = "expire" }
    }]
  })
}

# --- Datos --------------------------------------------------------------------------------------
resource "aws_s3_bucket" "fotos" {
  bucket_prefix = "${local.nombre}-fotos-"
  force_destroy = var.borrar_fotos_al_destruir
}

resource "aws_s3_bucket_public_access_block" "fotos" {
  bucket                  = aws_s3_bucket.fotos.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_policy" "solo_https" {
  bucket = aws_s3_bucket.fotos.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Sid       = "SoloHTTPS"
      Effect    = "Deny"
      Principal = "*"
      Action    = "s3:*"
      Resource  = [aws_s3_bucket.fotos.arn, "${aws_s3_bucket.fotos.arn}/*"]
      Condition = { Bool = { "aws:SecureTransport" = "false" } }
    }]
  })
  depends_on = [aws_s3_bucket_public_access_block.fotos]
}

resource "aws_dynamodb_table" "inspecciones" {
  name         = "${local.nombre}-inspecciones"
  billing_mode = "PAY_PER_REQUEST"
  hash_key     = "pk"
  range_key    = "id"

  attribute {
    name = "pk"
    type = "S"
  }
  attribute {
    name = "id"
    type = "S"
  }
  attribute {
    name = "lote"
    type = "S"
  }
  global_secondary_index {
    name            = "por_lote"
    projection_type = "ALL"
    key_schema {
      attribute_name = "lote"
      key_type       = "HASH"
    }
    key_schema {
      attribute_name = "id"
      key_type       = "RANGE"
    }
  }
}

# --- Lambda -------------------------------------------------------------------------------------
resource "random_password" "clave" {
  length  = 20
  special = false
}

resource "aws_cloudwatch_log_group" "api" {
  name              = "/aws/lambda/${local.nombre}"
  retention_in_days = 14
}

resource "aws_iam_role" "api" {
  name = local.nombre
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{
      Effect    = "Allow"
      Principal = { Service = "lambda.amazonaws.com" }
      Action    = "sts:AssumeRole"
    }]
  })
}

resource "aws_iam_role_policy" "api" {
  name = "minimo"
  role = aws_iam_role.api.id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      {
        Effect   = "Allow"
        Action   = ["logs:CreateLogStream", "logs:PutLogEvents"]
        Resource = "${aws_cloudwatch_log_group.api.arn}:*"
      },
      {
        Effect   = "Allow"
        Action   = ["s3:PutObject", "s3:GetObject"]
        Resource = "${aws_s3_bucket.fotos.arn}/inspecciones/*"
      },
      {
        Effect   = "Allow"
        Action   = ["dynamodb:PutItem", "dynamodb:UpdateItem", "dynamodb:Query"]
        Resource = [aws_dynamodb_table.inspecciones.arn, "${aws_dynamodb_table.inspecciones.arn}/index/por_lote"]
      },
    ]
  })
}

resource "aws_lambda_function" "api" {
  function_name = local.nombre
  role          = aws_iam_role.api.arn
  package_type  = "Image"
  image_uri     = "${aws_ecr_repository.api.repository_url}:${var.etiqueta_imagen}"
  architectures = ["x86_64"]
  memory_size   = 2048 # mas memoria tambien da mas CPU: baja el tiempo por foto
  timeout       = 29   # API Gateway corta a los 30 s

  environment {
    variables = {
      TABLA          = aws_dynamodb_table.inspecciones.name
      BUCKET         = aws_s3_bucket.fotos.id
      CLAVE_ACCESO   = random_password.clave.result
      UMBRAL_DEFECTO = var.umbral_defecto
      UMBRAL_OK      = var.umbral_ok
    }
  }
  depends_on = [aws_cloudwatch_log_group.api, aws_iam_role_policy.api]
}

# --- API publica (HTTPS) ------------------------------------------------------------------------
resource "aws_apigatewayv2_api" "api" {
  name          = local.nombre
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda" {
  api_id                 = aws_apigatewayv2_api.api.id
  integration_type       = "AWS_PROXY"
  integration_uri        = aws_lambda_function.api.invoke_arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "todo" {
  api_id    = aws_apigatewayv2_api.api.id
  route_key = "$default"
  target    = "integrations/${aws_apigatewayv2_integration.lambda.id}"
}

resource "aws_apigatewayv2_stage" "default" {
  api_id      = aws_apigatewayv2_api.api.id
  name        = "$default"
  auto_deploy = true
  default_route_settings { # tope de uso: protege el gasto y frena intentos de adivinar la clave
    throttling_rate_limit  = 5
    throttling_burst_limit = 10
  }
}

resource "aws_lambda_permission" "apigw" {
  statement_id  = "ApiGateway"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.api.function_name
  principal     = "apigateway.amazonaws.com"
  source_arn    = "${aws_apigatewayv2_api.api.execution_arn}/*/*"
}

# --- Alerta de gasto ----------------------------------------------------------------------------
resource "aws_budgets_budget" "mensual" {
  name         = local.nombre
  budget_type  = "COST"
  limit_amount = var.presupuesto_usd
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  dynamic "notification" {
    for_each = [50, 100]
    content {
      comparison_operator        = "GREATER_THAN"
      threshold                  = notification.value
      threshold_type             = "PERCENTAGE"
      notification_type          = "ACTUAL"
      subscriber_email_addresses = [var.correo_alertas]
    }
  }
}
