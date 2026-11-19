"""Servicio compartido para análisis de imágenes con Azure OpenAI Vision."""
import json

from app.core.config import settings


def analizar_imagen_con_ia(base64_img: str, mime_type: str, origen: str = "desconocido") -> dict:
    """
    Llama a Azure OpenAI Vision y retorna:
        {"es_comprobante": bool, "comprobante_num": str|None, "monto": float|None,
         "numero_destino": str|None, "nombre_destino": str|None, "destino_valido": bool}
    La IA decide destino_valido: es true si el destino coincide con el número
    autorizado O con alguno de los nombres autorizados (basta con uno de los dos).
    Lanza excepción si falla la llamada o el JSON no es parseable.
    """
    from openai import AzureOpenAI

    client = AzureOpenAI(
        azure_endpoint=settings.AZURE_OPENAI_ENDPOINT,
        api_key=settings.AZURE_OPENAI_API_KEY,
        api_version=settings.AZURE_OPENAI_API_VERSION,
    )

    nombres_autorizados = ", ".join(
        n.strip() for n in settings.CUENTA_DESTINO_NOMBRES.split(",") if n.strip()
    )
    sufijo_destino = settings.CUENTA_DESTINO_NUMERO[-4:]

    prompt = (
        "Eres un experto en comprobantes de pago colombianos (Nequi, Daviplata, Bancolombia, "
        "PSE, Efecty, Banco de Bogotá, etc.).\n\n"
        "TAREA: Determina si la imagen es un comprobante de pago o transferencia exitosa. "
        "Si lo es, extrae ÚNICAMENTE:\n"
        "1. El NÚMERO DE COMPROBANTE DE TRANSACCIÓN: es el código único que el banco o app "
        "asigna para identificar esa operación específica. Aparece etiquetado como: "
        "'No. aprobación', 'No. autorización', 'No. de referencia', 'No. de transacción', "
        "'Código de confirmación', 'Referencia', 'ID de transacción', 'Comprobante No.' o similar. "
        "IMPORTANTE — NO es: número de cuenta, número de celular, cédula, NIT, ni número de tarjeta.\n"
        "2. El MONTO TRANSFERIDO: valor numérico del dinero enviado/pagado, sin símbolos ni separadores.\n"
        "3. El NÚMERO DE CUENTA/CELULAR DESTINO: el número al que se envió el dinero "
        "(destinatario de la transferencia, NO el remitente).\n"
        "4. El NOMBRE DEL TITULAR DE LA CUENTA DESTINO: el nombre de la persona que recibe "
        "el dinero (destinatario, NO el remitente).\n\n"
        "5. DESTINO_VALIDO: determina si el destinatario de esta transferencia es la cuenta "
        f"autorizada, evaluando en este orden de prioridad:\n"
        f"   a) Es válido si el número de destino completo es '{settings.CUENTA_DESTINO_NUMERO}'.\n"
        f"   b) Es válido si el nombre del titular destino corresponde a alguno de: {nombres_autorizados}.\n"
        f"   c) Como ÚLTIMA prioridad (solo si no pudiste confirmar a) ni b), por ejemplo porque el "
        f"comprobante tapa u oculta los primeros dígitos del número): es válido si el número de destino "
        f"visible termina en '{sufijo_destino}'.\n"
        "Basta con que UNA de estas condiciones se cumpla para que sea válido. "
        "Si ninguna se cumple, o no tienes suficiente certeza, responde false.\n\n"
        "Responde ÚNICAMENTE con este JSON exacto (sin markdown, sin texto adicional):\n"
        '{"es_comprobante": true|false, "comprobante_num": "CODIGO_O_NULL", "monto": NUMERO_O_NULL, '
        '"numero_destino": "NUMERO_O_NULL", "nombre_destino": "NOMBRE_O_NULL", "destino_valido": true|false}\n\n'
        "Si la imagen NO es un comprobante de pago exitoso, responde con es_comprobante=false y nulls. "
        "Si no puedes leer con certeza el número o nombre del destinatario, responde null en ese campo."
    )

    extra = {}
    if settings.AZURE_OPENAI_TEMPERATURE.strip():
        extra["temperature"] = float(settings.AZURE_OPENAI_TEMPERATURE)

    response = client.chat.completions.create(
        model=settings.AZURE_OPENAI_DEPLOYMENT,
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{mime_type};base64,{base64_img}",
                            "detail": "high",
                        },
                    },
                ],
            }
        ],
        max_completion_tokens=1024,
        **extra,
    )

    from app.services.ia_tokens import registrar_uso

    registrar_uso(response, origen)  # la llamada ya costó tokens aunque el JSON no sea válido

    raw = response.choices[0].message.content.strip()
    resultado = json.loads(raw)

    resultado["numero_destino"] = resultado.get("numero_destino") or None
    resultado["nombre_destino"] = resultado.get("nombre_destino") or None
    resultado["destino_valido"] = bool(resultado.get("destino_valido"))
    return resultado

