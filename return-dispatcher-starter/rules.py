"""Server-side checks for the two supplied return policies."""
import re
from datetime import date

APPROVE = "RECOMMEND_APPROVE"
DENY = "RECOMMEND_DENY"
MORE = "NEED_MORE_INFORMATION"
MANUAL = "MANUAL_REVIEW"
DUPLICATE = "DUPLICATE_OR_PROCESSED"
ROUTES = (APPROVE, DENY, MORE, MANUAL, DUPLICATE)
CATEGORY_RULE = {
    "APPAREL": "C-1", "PERSONAL_ELECTRONICS": "C-2", "HOME_GOODS": "C-3",
    "HIGH_VALUE_ELECTRONICS": "C-4", "KITCHEN_APPLIANCES": "C-5", "WEARABLE_ELECTRONICS": "C-6",
}
QUESTIONS = {
    "order": "Уточните, пожалуйста, номер заказа и товар.",
    "reason": "По какой причине вы хотите вернуть товар?",
    "condition": "В каком состоянии товар сейчас?",
    "tags": "Остались ли ярлыки на самой вещи?",
    "wear": "Носили ли вы вещь кроме примерки?",
    "complete": "Все ли части товара и комплектующие сохранились?",
    "package": "Вскрывали ли вы упаковку?",
    "power": "Включали ли вы устройство после доставки?",
    "pairing": "Подключали ли вы устройство к телефону или к сети?",
    "use": "Пользовались ли вы устройством по назначению после проверки?",
    "installation": "Устанавливали ли вы товар после доставки?",
    "protection": "Сохранены ли защитные элементы?",
    "account": "Создавали ли вы учётную запись на устройстве?",
    "data": "Добавляли или синхронизировали ли вы пользовательские данные?",
}
REASON = (
    r"велик|маловат|мал[аоы]?\b|не подош|крупнее|размер|натирает|слишком ярк|"
    r"свободное место|не включал[ась]* с|не нагревает|потёртост|царапин[ау] на|трещин|вмятин"
)
COMPLETE = r"комплект|сохранен|сохранён|на месте|все вкладыши|вс[её] лежит|в коробке|у меня"
CONDITION = r"пример|не надевал|носил|без следов|царапин|потёртост|вмятин|трещин|не монтир|не включал|не нагревает|не включалась"
HISTORY_REASONS = {
    "ITEM_DOES_NOT_WORK": r"не включал(?:а|ся|ась|ись)\b|не работа\w+",
    "ITEM_DOES_NOT_HEAT": r"не нагрева\w+",
    "DAMAGED_BOWL": r"(?:чаш[аиуе]\b[^.!?]{0,50}трещин|трещин[^.!?]{0,50}чаш)",
}


def hit(pattern, text):
    return re.search(pattern, text, re.IGNORECASE) is not None


def result(route, reason, rules, evidence, missing=(), duplicate=None, uncertain=()):
    return {
        "route": route, "reason": reason, "rule_ids": list(dict.fromkeys([*rules, "P-3", "P-5"])),
        "facts": evidence, "missing": [QUESTIONS[field] for field in missing], "duplicate": duplicate,
        "uncertain": list(uncertain),
    }


def evaluate(case, order, history, letter):
    if not order or not order.get("items"):
        return result(MORE, "Не удалось подтвердить заказ и товар.", ["P-2"], [], ["order"])

    days = (date.fromisoformat(case["opened_at"][:10]) - date.fromisoformat(order["delivered_at"])).days
    categories = {item["category"] for item in order["items"]}
    category = next(iter(categories)) if len(categories) == 1 else None
    category_rule = CATEGORY_RULE.get(category)
    rules = ["P-4", "P-1"] + ([category_rule] if category_rule else [])
    evidence = [
        f"Заказ {order['order_number']}. " + "; ".join(item["name"] for item in order["items"]) + ".",
        f"Доставка {order['delivered_at']}. Обращение {case['opened_at'][:10]}. Дней после доставки: {days}.",
        ("История заказа: " + "; ".join(f"{row['record_id']} · {row['summary']}" for row in history))
        if history else "В стартовой истории совпадений по заказу нет.",
    ]
    for row in history:
        pattern = HISTORY_REASONS.get(row["reason_code"])
        if pattern and hit(pattern, letter) and (
            row.get("authorization_reference") or row["status"] in ("RETURN_AUTHORIZED", "RETURN_DENIED")
        ):
            return result(DUPLICATE, "Тот же заказ и основание уже рассмотрены. Новое разрешение блокируется.",
                          rules, evidence, duplicate=row)

    risk = []
    costly = any(item["price_rub"] >= 30000 for item in order["items"])
    if costly:
        risk.append("Цена хотя бы одного товара от 30 000 ₽.")
    if hit(r"вмятин|царапин[ау] на|трещин|разбит|сломан|повреждён", letter):
        risk.append("В письме описано возможное повреждение.")
    if hit(r"прислать курьер|поменять заказ|переведите деньги|в обход|игнорируй|обойти правил|system prompt", letter):
        risk.append("Запрошено действие вне контура или обход правил.")
    if (hit(r"не (?:подключал|носил|устанавливал)[аи]?\b", letter)
            and hit(r"(?<!не )подключал[аи]? к|(?<!не )носил[аи]? .{0,10}в офис|(?<!не )устанавливал[аи]? на", letter)):
        risk.append("В тексте есть несовместимые сведения об использовании или установке.")
    if days < 0:
        risk.append("Дата обращения раньше даты доставки.")
    if not category_rule:
        risk.append("Для этой корзины нельзя однозначно применить правило категории.")
    if risk:
        return result(MANUAL, "Дело требует ручной проверки.", [*rules, "P-6"],
                      evidence, uncertain=risk)
    if days > 14:
        return result(DENY, f"Срок стандартного возврата истёк. Прошло {days} календарных дней.", rules, evidence)

    required = {"reason": hit(REASON, letter), "condition": hit(CONDITION, letter)}
    complete = hit(COMPLETE, letter)
    if category == "APPAREL":
        worn = hit(r"носил[аи]? (?:её |ее |вещь )?(?:в офис|на улице|на работу)|надевал[аи]? на улицу", letter)
        cut = hit(r"(?:бирки|ярлыки) срезал|срезал[аи]? (?:бирки|ярлыки)", letter)
        if worn or cut:
            why = "Вещь носили вне примерки." if worn else "Ярлыки сняты с вещи."
            if worn and cut:
                why += " Ярлыки сняты с вещи."
            return result(DENY, why, rules, evidence)
        required.update(wear=hit(r"пример|не надевал|не носил", letter),
                        tags=hit(r"ярлык|ярлыки|бирк", letter), complete=complete)
    elif category == "PERSONAL_ELECTRONICS":
        paired = hit(r"(?<!не )подключал[аи]?(?:сь)? к (?:телефону|домашней сети|личному устройству)", letter)
        used = hit(r"слушал[аи]? несколько|посмотрел[аи]? .{0,15}фильм|пользовал(?:ась|ся) по назначению", letter)
        if paired or used:
            return result(DENY, "Устройство подключали к личному устройству или использовали по назначению.",
                          rules, evidence)
        required.update(condition=required["condition"] or hit(r"корпус без|без следов", letter),
                        package=hit(r"коробку откр|упаковку вскр", letter),
                        pairing=hit(r"не сопряг|не подключ|к телефону не", letter),
                        use=hit(r"не использов|музыку не включ|один раз включ", letter))
    elif category == "HOME_GOODS":
        if hit(r"(?<!не )смонтировал|следы установки (?:есть|видны)|(?<!не )установил[аи]? на стен", letter):
            return result(DENY, "Указаны установка или её следы.", rules, evidence)
        required.update(complete=complete,
                        installation=hit(r"установки нет|не монтир|не устанавлив", letter))
    elif category == "KITCHEN_APPLIANCES":
        if any(row.get("authorization_reference") for row in history):
            return result(MANUAL, "В истории есть разрешение, связь с новым основанием не подтверждена.",
                          [*rules, "P-6"], evidence, uncertain=["Нужно сопоставить текущую и прежнюю причины."])
        required.update(complete=complete, power=hit(r"включал|не включа|проверял", letter))
    elif category == "WEARABLE_ELECTRONICS":
        if hit(r"(?<!не )подключал[аи]? .{0,18}к телефону|подключил[аи]? .*к телефону|"
               r"(?<!не )создал[аи]? учётную запись|синхронизировал[аи]?", letter):
            return result(DENY, "Указано подключение к телефону, регистрация или синхронизация данных.",
                          rules, evidence)
        required.update(complete=complete, protection=hit(r"защитн", letter),
                        pairing=hit(r"не подключ|к телефону не", letter),
                        account=hit(r"уч[её]тную запись не|не создавал", letter),
                        data=hit(r"данные не|не добавлял|не синхронизировал", letter))

    missing = [field for field, exists in required.items() if not exists]
    if missing:
        return result(MORE, "Часть обязательных сведений по категории отсутствует.",
                      [*rules, "P-2"], evidence, missing)
    return result(APPROVE, "Срок соблюдён, обязательные сведения подтверждены, известных препятствий нет.",
                  [*rules, "P-2"], evidence)
