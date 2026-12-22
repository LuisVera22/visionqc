variable "cuenta_aws" {
  description = "Número de 12 dígitos de la cuenta donde se despliega"
  type        = string
  validation {
    condition     = can(regex("^[0-9]{12}$", var.cuenta_aws))
    error_message = "Debe tener 12 dígitos."
  }
}

variable "correo_alertas" {
  description = "Correo que recibe los avisos de gasto"
  type        = string
}

variable "etiqueta_imagen" {
  description = "Etiqueta de la imagen en ECR (la pone desplegar.ps1)"
  type        = string
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "presupuesto_usd" {
  description = "Tope mensual de aviso (toda la cuenta). Avisa al 50 % y al 100 %; no corta el servicio"
  type        = string
  default     = "20"
}

variable "umbral_defecto" {
  description = "Probabilidad de moho desde la que se marca como moho"
  type        = string
  default     = "0.5"
}

variable "umbral_ok" {
  description = "Probabilidad de ok desde la que se acepta; por debajo pide revisión"
  type        = string
  default     = "0.85"
}

variable "borrar_fotos_al_destruir" {
  description = "Si es true, terraform destroy también borra las fotos guardadas"
  type        = bool
  default     = false
}
