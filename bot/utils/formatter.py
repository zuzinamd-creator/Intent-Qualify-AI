from core import ConsultationRequest


def format_collected_request(request: ConsultationRequest) -> str:
    """
    Форматирует данные заявки на консультацию в красивый текст для оператора.
    """
    lines = [
        "🚀 **Новая заявка на автоматизацию**",
        "",
        f"👤 **Имя:** {request.name or '-'}",
        f"📞 **Контакт:** {request.contact or '-'}",
        f"🛠 **Бизнес-задача:** {request.business_task or '-'}",
        f"⚙️ **Текущие инструменты:** {request.current_tools or '-'}",
        f"💰 **Бюджет:** {request.budget_range or '-'}",
        f"⏰ **Срочность:** {request.urgency or '-'}",
    ]
    return "\n".join(lines)