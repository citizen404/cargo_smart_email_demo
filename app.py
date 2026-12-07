import imaplib
import email
from email.header import decode_header, make_header
import json
import os
import time
import requests
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict
from typing import Literal
import base64

# --- КЛАСС НАСТРОЕК (ПАРСИНГ .ENV И АРХИТЕКТУРНЫЕ ПЕРЕМЕННЫЕ) ---
class Settings(BaseSettings):
    yandex_email: str
    yandex_password: str
    imap_server: str = "imap.yandex.ru"
    db_file: str = "cargo_leads.json"
    suspect_file: str = "suspected_leads.json"
    examples_file: str = "examples.json"
    poll_interval: int = 10

    # Архитектурный переключатель для расширяемости решения:
    # "local" — демо-режим (запуск на Mac через GGUF)
    # "remote_api" — production-режим (запросы к серверу Ollama/vLLM в контуре компании)
    LLM_MODE: Literal["local", "remote_api"] = "local"
    # URL корпоративного сервера моделей (замените на адрес в контуре компании)
    REMOTE_LLM_URL: str = "http://localhost:11434/v1/chat/completions"
    # Имя модели для удаленного сервера (например, llama3.2:1b или qwen2.5:7b)
    REMOTE_MODEL_NAME: str = "llama3.2:1b"

    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8', extra='ignore')

config = Settings()

# --- PYDANTIC СХЕМА ДЛЯ ВАЛИДАЦИИ ОТВЕТА LLM ---
class CargoLead(BaseModel):
    status: Literal["relevant", "not_relevant", "suspect"] = Field(
        description="relevant — точный запрос, not_relevant — спам/другое, suspect — сомнения."
    )
    route: str | None = Field(default=None, description="Маршрут перевозки.")
    date: str | None = Field(default=None, description="Дата или период.")
    weight: str | None = Field(default=None, description="Вес груза.")
    cargo_type: str | None = Field(default=None, description="Тип груза.")


# --- ИНИЦИАЛИЗАЦИЯ ДВИЖКА (В ЗАВИСИМОСТИ ОТ РЕЖИМА) ---
local_model = None

if config.LLM_MODE == "local":
    print("🤖 Режим ДЕМО: Загрузка локального GGUF движка...")
    try:
        from llama_cpp import Llama
        MODEL_FILENAME = "Llama-3.2-1B-Instruct-Q4_K_M.gguf"
        if not os.path.exists(MODEL_FILENAME):
            raise FileNotFoundError(f"Файл модели '{MODEL_FILENAME}' не найден в папке проекта!")
        
        local_model = Llama(model_path=MODEL_FILENAME, n_ctx=2048, n_gpu_layers=-1)
        print("✅ Локальная модель успешно загружена.")
    except Exception as e:
        print(f"❌ Ошибка инициализации локального движка: {e}")
        print("Проверьте установку llama-cpp-python или переключите LLM_MODE в remote_api.")
else:
    print(f"🌐 Режим PRODUCTION: Система будет слать REST API запросы на {config.REMOTE_LLM_URL}")


def load_few_shot_prompt() -> str:
    """Загружает примеры из JSON и форматирует их в текст для промпта."""
    if not os.path.exists(config.examples_file):
        return ""
    try:
        with open(config.examples_file, 'r', encoding='utf-8') as f:
            examples = json.load(f)
        prompt_block = "Вот примеры правильной обработки писем для контекста:\n"
        for i, ex in enumerate(examples, 1):
            prompt_block += f"\nПример {i} ({ex.get('description', '')}):\n"
            prompt_block += f"Письмо: \"{ex.get('email', '')}\"\n"
            expected_str = json.dumps(ex.get('expected_json', {}), ensure_ascii=False)
            prompt_block += f"Ответ: {expected_str}\n"
        return prompt_block
    except Exception as e:
        print(f"Предупреждение: Не удалось загрузить примеры: {e}")
        return ""


def analyze_with_llm(text: str) -> CargoLead:
    """Отправляет текст на анализ ИИ (локально или по сети в зависимости от настроек)."""
    few_shot_context = load_few_shot_prompt()

    system_prompt = f"""Ты — интеллектуальный мультиязычный сортировщик писем в логистической компании. 
Внимательно изучи входящее письмо (на русском или английском) и определи его категорию.

Выдай ответ СТРОГО в формате JSON, соответствующем этой схеме:
{{
  "status": "relevant" или "not_relevant" или "suspect",
  "route": "Маршрут перевозки или null",
  "date": "Дата/период или null",
  "weight": "Вес груза или null",
  "cargo_type": "Тип груза или null"
}}

{few_shot_context}
Строго следуй логике из примеров выше для нового письма."""

    user_prompt = f"Текст письма:\n\"\"\"{text}\"\"\"\nОтвет в JSON:"
    
    result_text = ""
    
    try:
        # ВАРИАНТ 1: ЗАПРОС К УДАЛЕННОМУ СЕРВЕРУ (OLLAMA / VLLM)
        if config.LLM_MODE == "remote_api":
            payload = {
                "model": config.REMOTE_MODEL_NAME,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                "temperature": 0.0,
                # Аппаратный контроль корректности JSON структуры на стороне сервера
                "response_format": {"type": "json_object"} 
            }
            response = requests.post(config.REMOTE_LLM_URL, json=payload, timeout=20)
            response.raise_for_status()
            result_text = response.json()["choices"][0]["message"]["content"].strip()
            
        # ВАРИАНТ 2: ЛОКАЛЬНЫЙ ЗАПУСК ДЛЯ ДЕМО НА MAC
        else:
            if local_model is None:
                raise RuntimeError("Локальная модель не инициализирована!")
                
            response = local_model.create_chat_completion(
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.0,
                response_format={"type": "json_object", "schema": CargoLead.model_json_schema()}
            )
            result_text = response["choices"][0]["message"]["content"].strip()

        # Валидируем полученную JSON-строку через Pydantic схему
        return CargoLead.model_validate_json(result_text)
        
    except Exception as e:
        print(f"⚠ Ошибка при обработке или валидации ИИ: {e}. Сырой ответ: {result_text}")
        return CargoLead(status="suspect", route="Ошибка разбора ответа ИИ")


def save_to_file(file_path: str, lead: CargoLead, original_email: dict):
    """Универсальная функция сохранения результатов."""
    data = []
    if os.path.exists(file_path):
        with open(file_path, 'r', encoding='utf-8') as f:
            try:
                data = json.load(f)
            except json.JSONDecodeError:
                data = []
                
    record = {
        "analysis": lead.model_dump(),
        "original_email": original_email,
        "processed_at": time.strftime("%Y-%m-%d %H:%M:%S")
    }
    
    data.append(record)
    with open(file_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=4)


def main():
    print("Смотритель почты запущен. Ожидание писем...")
    while True:
        try:
            # Безопасное SSL подключение с явным указанием стандартного порта IMAP
            mail = imaplib.IMAP4_SSL(config.imap_server, 993)
            mail.login(config.yandex_email, config.yandex_password)
            mail.select("inbox")
            status, messages = mail.search(None, 'UNSEEN')
            
            email_ids = []
            if messages and messages[0]:
                raw_data = messages[0]
                if isinstance(raw_data, bytes):
                    email_ids = raw_data.split()
                elif isinstance(raw_data, str):
                    email_ids = raw_data.encode().split()

            if email_ids:
                print(f"📬 Найдено новых писем: {len(email_ids)}")
                for e_id in email_ids:
                    status, msg_data = mail.fetch(e_id, '(RFC822)')

                    for response_part in msg_data:
                        if isinstance(response_part, tuple):
                            # Извлекаем сырые байты письма
                            raw_email = response_part[1]
                            
                            # Железобетонный парсинг байт в объект сообщения
                            if isinstance(raw_email, bytes):
                                msg = email.message_from_bytes(raw_email)
                            else:
                                msg = email.message_from_string(str(raw_email))
                            
                            # Безопасное декодирование темы письма
                            subject_header = msg.get("Subject", "")
                            try:
                                # Проверяем, зашифрована ли тема в Base64 (UTF-8)
                                if "?B?" in str(subject_header):
                                    # Вырезаем саму зашифрованную часть из строки вида =?UTF-8?B?XXX==?=
                                    raw_b64 = str(subject_header).split("?B?")[1].split("?=")[0]
                                    subject = base64.b64decode(raw_b64).decode("utf-8", errors="ignore")
                                else:
                                    subject = str(make_header(decode_header(str(subject_header))))
                            except Exception:
                                subject = str(subject_header)
                            
                            # Извлечение тела письма с автоматическим определением кодировки
                            body = ""
                            if msg.is_multipart():
                                for part in msg.walk():
                                    if part.get_content_type() == "text/plain":
                                        payload = part.get_payload(decode=True)
                                        if payload:
                                            charset = part.get_content_charset() or "utf-8"
                                            body = payload.decode(charset, errors="ignore")
                                            break
                            else:
                                payload = msg.get_payload(decode=True)
                                if payload:
                                    # Если это просто байтовая строка из Mock, декодируем безопасно
                                    try:
                                        body = payload.decode("utf-8")
                                    except UnicodeDecodeError:
                                        body = payload.decode("latin-1", errors="ignore")
                            
                            # Если тело осталось пустым, пробуем взять сырой payload
                            if not body and payload:
                                body = str(payload)

                            print(f"🔍 Анализируем: \"{subject}\"")
                            em_dict = {"subject": subject, "body": body}
                            analysis = analyze_with_llm(f"Тема: {subject}\nТекст: {body}")
                            
                            if analysis.status == "relevant":
                                print(f"🔥 Валидная заявка! Маршрут: {analysis.route}")
                                save_to_file(config.db_file, analysis, em_dict)
                            elif analysis.status == "suspect":
                                print(f"⚠️ Сомнения в заявке. Отправлено на ручную проверку.")
                                save_to_file(config.suspect_file, analysis, em_dict)
                            else:
                                print("✕ Не релевантно (спам/инфо).")
                                
                            mail.store(e_id, '+FLAGS', '\\Seen')
            mail.logout()
        except Exception as e:
            print(f"Ошибка в основном цикле обработки: {e}")
            
        time.sleep(config.poll_interval)
