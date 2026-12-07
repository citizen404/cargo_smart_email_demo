import imaplib
import sys
from unittest.mock import MagicMock

# --- НАБОР ТЕСТОВЫХ ПИСЕМ (MOCK DATA) ---
MOCK_EMAILS = [
    # 1. Валидная заявка (Медоборудование Казань -> Новосибирск)
    (b'1', b'Subject: =?UTF-8?B?0JfQsNGP0LLQutCwINC90LAg0YDQYfGB0YfQtdGCINC/0LXRgNC10LLQvtC30LrQuA==?=\n\n'
           + "Добрый день! Просим рассчитать перевозку 12 тонн медицинского оборудования из Казани в Новосибирск. Планируемая дата вылета 29.10.2026.".encode("utf-8")),
    
    # 2. Валидная заявка (Автозапчасти Москва -> Ереван)
    (b'2', b'Subject: =?UTF-8?B?0JfQsNC/0YDQvtGBINC90LAg0L/QtdGA0LXQstC+0LrYgyDQnNC+0YHQutCy0LAg4YvZINCV0YDQtdCy0LDQvQ==?=\n\n'
           + "Коллеги, нужна перевозка Москва — Ереван, 8500 кг автозапчастей. Желательная дата — 3 ноября.".encode("utf-8")),
    
    # 3. Валидная заявка на английском (Электроника Стамбул -> Ташкент)
    (b'3', b'Subject: Quotation request: Istanbul to Tashkent\n\n'
           + b'Please provide your best quotation for 5 tons of electronics from Istanbul to Tashkent. Expected departure: 05 NOV 2026.'),
    
    # 4. Валидная заявка, но с плавающей датой (Текстиль Ташкент -> Бишкек)
    (b'4', b'Subject: =?UTF-8?B?0L/QtdGA0LXQstC+0LfQutCwINGC0LXQutGB0YLQuNC70Y8=?=\n\n'
           + "Здравствуйте! Интересует возможность перевозки 14 тонн текстильной продукции из Ташкента в Бишкек. Дату пока уточняем.".encode("utf-8")),
    
    # 5. Валидная заявка авиа (Скоропорт SVO -> DXB)
    (b'5', b'Subject: =?UTF-8?B?0KDQsNGB0YfQtdGCINC00L7RgdGC0LDQstC60LggU1ZPLURYQg==?=\n\n'
           + "Добрый день. Подскажите стоимость доставки скоропортящегося груза, 3500 кг. Маршрут SVO–DXB, желательно на следующей неделе.".encode("utf-8")),
    
    # 6. Не релевантно: Документы по прошедшему рейсу (Спам/Инфо)
    (b'6', b'Subject: =?UTF-8?B?0J7QsdC90L7QstC70LXQvdC90YvQtSDQtNC+0LrRg9C80LXQvdGC0Ysg0L/QviDRgNC10LnRgdGD?=\n\n'
           + "Коллеги, направляем обновлённые документы по рейсу от 15.10.2026. Просим подтвердить получение.".encode("utf-8")),
    
    # 7. Не релевантно: Бухгалтерский счёт (Спам/Инфо)
    (b'7', b'Subject: =?UTF-8?B?0KHRh9C10YIg0LfQsCDQsNGN0YDQvtC/0L7RgNGC0L7QstC+0LUg0L7QsdGB0LvRg9C20LjQstCw0L3QuNC1?=\n\n'
           + "Добрый день! Направляем счёт за аэропортовое обслуживание. Просим произвести оплату до конца недели.".encode("utf-8")),
    
    # 8. Подозрение / Апдейт (Трекинг статуса по авианакладной) -> статус suspect
    (b'8', b'Subject: =?UTF-8?B?0KPRgtC+0YfQvdC10L3QuNC1INGB0YLQsNGC0YPRgdCwINC00L7RgdGC0LDQstC60Lgg0L/QviBBV0I=?=\n\n'
           + "Просьба уточнить статус доставки по AWB 123-45678901. Груз до сих пор не получен.".encode("utf-8")),
    
    # 9. Подозрение / Апдейт (Уточнение параметров к старому запросу) -> статус suspect
    (b'9', b'Subject: =?UTF-8?B?0KPRgtC+0YfQvdC10L3QuNC1INC/0L4g0LfQsNC/0YDQvtGB0YMgKNC40LfQvNC10L3QtdC90Lg0ZSDRstC10YHQsCk=?=\n\n'
           + "Коллеги, по ранее направленному запросу уточняем: вес изменился с 8 до 9,5 тонн, груз — промышленное оборудование.".encode("utf-8")),
    
    # 10. Не релевантно: Приглашение на мероприятие (Спам)
    (b'10', b'Subject: =?UTF-8?B?0J/RgNC40LPQu9Cw0YjQtdC90Lg0ZSDQvdCwINC60L7QvdRh0LXRgNC10L3RhtC40Y4=?=\n\n'
            + "Уважаемые партнёры! Приглашаем вас принять участие в международной конференции по грузовой авиации.".encode("utf-8"))
]


# Создаем глобальный виртуальный ящик на верхнем уровне
CURRENT_VIRTUAL_INBOX = list(MOCK_EMAILS)

class MockIMAP4_SSL:
    """Заглушка, имитирующая поведение реального IMAP сервера Яндекса."""
    # Принимаем *args и **kwargs, чтобы переваривать порт 993 от app.py
    def __init__(self, host, *args, **kwargs):
        self.host = host
        global CURRENT_VIRTUAL_INBOX
        self.emails = CURRENT_VIRTUAL_INBOX

    def login(self, user, password):
        print(f"[MOCK IMAP] Локальная авторизация для пользователя: {user}")
        return ('OK', [b'LOGIN completed'])

    def select(self, mailbox='INBOX'):
        return ('OK', [bytes(str(len(self.emails)), 'utf-8')])

    def search(self, charset, criterion):
        # Если в глобальном ящике еще есть письма — отдаем их ID через пробел
        if self.emails:
            ids_str = b' '.join([item[0] for item in self.emails])
            return ('OK', [ids_str])
        # Если писем нет — отдаем пустую строку
        return ('OK', [b''])

    def fetch(self, message_set, message_parts):
        for e_id, e_bytes in self.emails:
            if e_id == message_set:
                # Возвращаем структуру, строго соответствующую imaplib
                return ('OK', [(b'1 (RFC822 {100})', e_bytes)])
        return ('NO', [b'Not found'])

    def store(self, message_set, command, flags):
        global CURRENT_VIRTUAL_INBOX
        # При пометке SEEN удаляем письмо из глобального ящика навсегда
        CURRENT_VIRTUAL_INBOX = [item for item in CURRENT_VIRTUAL_INBOX if item[0] != message_set]
        self.emails = CURRENT_VIRTUAL_INBOX
        return ('OK', [b'FLAGS updated'])

    def logout(self):
        return ('BYE', [b'IMAP4_SSL server signed off'])

# Подменяем системный модуль imaplib нашей заглушкой ДО импорта app
imaplib.IMAP4_SSL = MockIMAP4_SSL

if __name__ == "__main__":
    print("⚠️ Запуск системы в режиме локального тестирования (Mock IMAP)...")
    print("🔄 Загрузка основного приложения...")
    
    # Импортируем наше основное приложение
    import app
    
    try:
        app.main()
    except KeyboardInterrupt:
        print("\n⏹ Тестирование завершено пользователем.")
