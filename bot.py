"""Run the Ded Moroz quest in private Telegram chats."""
import os
import queue
import threading
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ACCOUNT = "ded_moroz2027_bot"
INSTRUCTIONS = "Введите 2026 или 2027, чтобы посмотреть видео. 🎄"
TOKEN_PATTERN = r"[0-9]+:[A-Za-z0-9_-]{20,}"


class TelegramError(Exception):
    def __init__(self, code, message, retry_after=0):
        super().__init__(message)
        self.code = code
        self.retry_after = retry_after


class RejectRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Telegram:
    def __init__(self, token, origin="https://api.telegram.org"):
        self.token = token
        self.endpoint = f"{origin}/bot{token}/"
        self.opener = urllib.request.build_opener(RejectRedirect())

    def request(self, method, fields=None, video_file=None):
        fields = fields or {}
        if video_file:
            body, content_type = video_request(fields, video_file)
        else:
            body = urllib.parse.urlencode(fields).encode("utf-8")
            content_type = "application/x-www-form-urlencoded"

        request = urllib.request.Request(
            self.endpoint + method, body, {"Content-Type": content_type}
        )
        status = 200
        try:
            with self.opener.open(request, timeout=80) as response:
                payload = response.read()
        except urllib.error.HTTPError as error:
            status = error.code
            with error:
                payload = error.read()
        except (OSError, urllib.error.URLError):
            raise TelegramError(0, "Нет связи с Telegram. Проверьте интернет.") from None
        try:
            result = json.loads(payload)
        except ValueError:
            raise TelegramError(status, "Telegram не вернул ожидаемый ответ.") from None
        if not result.get("ok"):
            code = result.get("error_code", status)
            message = str(result.get("description", "Ошибка Telegram")).replace(
                self.token, "<токен>"
            )
            retry = result.get("parameters", {}).get("retry_after", 0)
            raise TelegramError(code, message, retry)
        return result["result"]


def video_request(fields, path):
    boundary = uuid.uuid4().hex
    parts = []
    for name, value in fields.items():
        parts.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
            f"\r\n\r\n{value}\r\n".encode("utf-8")
        )
    parts.append(
        (
            f'--{boundary}\r\nContent-Disposition: form-data; name="video"; '
            f'filename="{path.name}"\r\nContent-Type: video/mp4\r\n\r\n'
        ).encode("ascii")
    )
    parts.extend((path.read_bytes(), f"\r\n--{boundary}--\r\n".encode("ascii")))
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def normalize(text):
    return " ".join(text.casefold().split())


class Quest:
    def __init__(self, telegram, folder=ROOT):
        self.telegram = telegram
        self.folder = folder
        self.video_ids = {}

    def send_video(self, chat_id, name, caption):
        fields = {"chat_id": chat_id, "caption": caption, "supports_streaming": "true"}
        if name in self.video_ids:
            try:
                self.telegram.request("sendVideo", {**fields, "video": self.video_ids[name]})
                return
            except TelegramError as error:
                if error.code != 400:
                    raise
                del self.video_ids[name]
        sent = self.telegram.request("sendVideo", fields, self.folder / name)
        video_id = sent.get("video", {}).get("file_id")
        if video_id:
            self.video_ids[name] = video_id

    def handle(self, update):
        message = update.get("message", {})
        chat = message.get("chat", {})
        if chat.get("type") != "private":
            return
        chat_id = chat["id"]
        text = normalize(message.get("text", ""))
        command = text.split(" ", 1)[0]
        if command in {"/start", f"/start@{ACCOUNT}"}:
            self.telegram.request("sendMessage", {"chat_id": chat_id, "text": INSTRUCTIONS})
        elif text == "2026":
            self.send_video(chat_id, "welcome.mp4", "С Новым 2026 годом! 🎄")
        elif text == "2027":
            self.send_video(chat_id, "ending.mp4", "С Новым 2027 годом! 🎄")
        else:
            self.telegram.request("sendMessage", {"chat_id": chat_id, "text": INSTRUCTIONS})

    def listen(self):
        offset = 0
        while True:
            try:
                updates = self.telegram.request(
                    "getUpdates",
                    {"offset": offset, "timeout": 30, "allowed_updates": '["message"]'},
                )
            except TelegramError as error:
                if error.code in (401, 403, 404, 409):
                    raise
                print(f"Связь прервалась: {error} Повторяю…", flush=True)
                time.sleep(max(4, error.retry_after))
                continue
            for update in updates:
                try:
                    self.handle(update)
                except TelegramError as error:
                    if error.code == 429:
                        time.sleep(max(1, error.retry_after))
                        break
                    if error.code == 0:
                        print("Связь потеряна при отправке видео. Повторяю…", flush=True)
                        time.sleep(4)
                        break
                    print(f"Сообщение не отправилось: {error}", flush=True)
                offset = update["update_id"] + 1


def run_bot(token, report):
    try:
        for name in ("welcome.mp4", "ending.mp4"):
            if not (ROOT / name).is_file():
                raise ValueError(f"Файл {name} не найден. Распакуйте архив целиком.")
        api = Telegram(token)
        if api.request("getMe").get("username", "").casefold() != ACCOUNT:
            raise ValueError(f"Этот токен от другого бота. Нужен токен @{ACCOUNT}.")
        if api.request("getWebhookInfo").get("url"):
            raise ValueError("Бот уже подключён к другому сервису через webhook.")
        report("running", f"Бот работает. Отправьте 2026 или 2027 в @{ACCOUNT}. Оставьте это окно открытым.")
        Quest(api).listen()
    except TelegramError as error:
        message = {401: "Telegram отклонил токен.", 404: "Telegram не узнал токен.",
                   409: "Запущена ещё одна копия бота. Закройте её и повторите."}
        report("error", message.get(error.code, str(error)))
    except ValueError as error:
        report("error", str(error).replace(token, "…"))
    except Exception as error:
        report("error", f"Ошибка запуска ({type(error).__name__}).")


def main():
    import tkinter as tk
    from tkinter import ttk
    window = tk.Tk()
    events = queue.Queue()
    window.title("Дед Мороз — подключение бота")
    window.resizable(False, False)
    window.attributes("-topmost", True)
    panel = ttk.Frame(window, padding=20)
    panel.grid(sticky="nsew")
    ttk.Label(panel, text="Скопируйте новый токен в чате с BotFather.").grid(
        row=0, column=0, columnspan=2, sticky="w"
    )
    token_field = ttk.Entry(panel, width=43, show="●")
    token_field.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 8))
    status = tk.StringVar(value="Нажмите «Вставить токен».")
    ttk.Label(panel, textvariable=status, wraplength=365).grid(
        row=2, column=0, columnspan=2, sticky="w", pady=(0, 10)
    )
    busy = False

    def paste():
        try:
            clipboard = window.clipboard_get()
        except tk.TclError:
            status.set("Буфер пуст. Скопируйте токен в BotFather ещё раз.")
            return
        matches = re.findall(rf"(?<![\w:-]){TOKEN_PATTERN}(?![\w:-])", clipboard)
        if len(matches) != 1:
            status.set("Скопируйте один токен из сообщения BotFather и нажмите «Вставить токен».")
            return
        token_field.delete(0, tk.END)
        token_field.insert(0, matches[0])
        status.set("Токен вставлен. Нажмите «Продолжить».")
        continue_button.focus_set()

    def accept(event=None):
        nonlocal busy
        if busy:
            return
        candidate = token_field.get().strip()
        if not re.fullmatch(TOKEN_PATTERN, candidate):
            status.set("Вставьте токен из BotFather. Он выглядит как цифры, двоеточие и длинный ключ.")
            return
        busy = True
        token_field.delete(0, tk.END)
        for widget in (token_field, paste_button, continue_button):
            widget.state(["disabled"])
        status.set("Подключаюсь к Telegram…")
        threading.Thread(target=run_bot, args=(candidate, lambda kind, msg: events.put((kind, msg))), daemon=True).start()

    def update_status():
        nonlocal busy
        while not events.empty():
            kind, message = events.get_nowait()
            status.set(message)
            window.title("Дед Мороз — " + ("бот работает" if kind == "running" else "ошибка подключения"))
            if kind == "error":
                busy = False
                for widget in (token_field, paste_button, continue_button):
                    widget.state(["!disabled"])
        window.after(200, update_status)

    paste_button = ttk.Button(panel, text="Вставить токен", command=paste)
    paste_button.grid(row=3, column=0, sticky="w")
    continue_button = ttk.Button(panel, text="Продолжить", command=accept)
    continue_button.grid(row=3, column=1, sticky="e")
    window.bind("<Return>", accept)
    token_field.focus_set()
    initial = os.environ.pop("QUEST_SESSION_KEY", "")
    if initial:
        token_field.insert(0, initial)
        window.after_idle(accept)
    update_status()
    window.mainloop()


if __name__ == "__main__":
    main()
