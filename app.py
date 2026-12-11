import datetime
import json
import os
import re
import threading
import urllib.request

import gspread
from flask import Flask, abort, request
from linebot import LineBotApi, WebhookHandler
from linebot.exceptions import InvalidSignatureError, LineBotApiError
from linebot.models import FileMessage, JoinEvent, MemberJoinedEvent, MemberLeftEvent, MessageEvent, TextMessage, TextSendMessage
from oauth2client.service_account import ServiceAccountCredentials


LINE_CHANNEL_ACCESS_TOKEN = 'gQCIduqRTEeTTuGsb2Lzu1HDCYjXy/rFYTs2AJ4PqYzpTr/z0CeKH7fei7ANqatfLiDRBjcHZ6ddHp63EUx9IAz8ihbnj9RGPkO9bPI/ht54Xz8V9T4ljNnevzOilFM7WlcSg983CYXimz6Wu7WraAdB04t89/1O/w1cDnyilFU='
LINE_CHANNEL_SECRET = '6193d996f3609b069c00a6f5a0741b7b'
GOOGLE_SHEET_NAME = 'ระบบนับจำนวนเคส'
MEMBER_LOG_SHEET_NAME = 'MemberLog'
USER_CACHE_SHEET_NAME = 'UserCache'
BOT_LABEL = 'Vplus'
TELEGRAM_BOT_TOKEN = os.environ.get('TELEGRAM_BOT_TOKEN', '9285650562:AAF9-SbljZscKOMfM3BE3WE1TtqjsKTOUZg').strip()
TELEGRAM_CHAT_ID = os.environ.get('TELEGRAM_CHAT_ID', '-5022753334').strip()
TELEGRAM_NOTIFY_ON_LEAVE = True
CREDENTIALS_FILE = 'credentials.json'

SUMMARY_COMMANDS = ["สรุปยอด", "เช็คยอด", "ยอดวันนี้"]

QUESTION_WORDS = [
    "ไหม", "มั้ย", "มั๊ย", "ยัง", "หรอ", "รึเปล่า", "หรือเปล่า",
    "ได้ปะ", "ได้ป่ะ", "รึยัง", "หรือยัง", "?", "สอบถาม", "ขอ",
    "ด้วย", "หน่อย", "ป่ะ", "ปะ", "หรือไม่", "ใช่ไหม", "แจ้ง", "ขอบคุณ",
    "รอผล", "รอ", "การ", "ไม่", "ก่อน", "เช็ค", "จาก", "หลัง", "ไม่อนุมัติ",
    "นะคะ", "นะค่ะ", "แล้ว"
]

APPROVE_KEYWORDS = [
    "อนุมัติ", "อนุมัติครับ", "อนุมัติค่ะ", "อนุมัต", "อนมัติ",
    "ทำระบบได้เลย"
]

RELEASE_KEYWORDS = [
    "ปล่อยเครื่อง", "ปล่อยได้", "ปล่อยเลย", "ปล่อยเคส", "ปล่อย", "ปลอ่ย", "ปลอย",
    "รบกวนแจ้งลูกค้าก่อน","ห้ามลูกค้าออกจาก iCloud โดยไม่มีเหตุจำเป็น"
]

IGNORE_FILE_KEYWORDS = ["IT4", "หนังสือให้ความยินยอม"]

app = Flask(__name__)
line_bot_api = LineBotApi(LINE_CHANNEL_ACCESS_TOKEN)
handler = WebhookHandler(LINE_CHANNEL_SECRET)


def get_worksheet(sheet_name):
    scope = [
        'https://spreadsheets.google.com/feeds',
        'https://www.googleapis.com/auth/drive'
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME)
    return sheet.worksheet(sheet_name)


def get_or_create_worksheet(sheet_name, headers=None):
    scope = [
        'https://spreadsheets.google.com/feeds',
        'https://www.googleapis.com/auth/drive'
    ]
    creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
    client = gspread.authorize(creds)
    sheet = client.open(GOOGLE_SHEET_NAME)
    try:
        ws = sheet.worksheet(sheet_name)
    except gspread.exceptions.WorksheetNotFound:
        ws = sheet.add_worksheet(title=sheet_name, rows=1000, cols=10)
        if headers:
            ws.append_row(headers)
    return ws


def safe_cell(row, index):
    return row[index].strip() if len(row) > index and row[index] else ""


def sync_group_name(group_id):
    try:
        summary = line_bot_api.get_group_summary(group_id)
        current_line_name = summary.group_name
    except Exception:
        current_line_name = f"Group_{group_id[-4:]}"

    try:
        sh = get_worksheet('Shops')
        try:
            cell = sh.find(group_id)
            stored_name = sh.cell(cell.row, 2).value
            if stored_name != current_line_name:
                sh.update_cell(cell.row, 2, current_line_name)
            return current_line_name
        except Exception:
            sh.append_row([group_id, current_line_name])
            return current_line_name
    except Exception as e:
        print(f"Error syncing group name: {e}")
        return current_line_name


def extract_login_info(text):
    normalized_text = text.replace("\r\n", "\n")
    link_match = re.search(r'https?://[^\s]+', normalized_text, re.IGNORECASE)
    username_match = re.search(
        r'(?im)^\s*(?:user|username|ชื่อผู้ใช้)\s*[:：]\s*(.+?)\s*$',
        normalized_text
    )
    password_match = re.search(
        r'(?im)^\s*(?:pass|password|รหัสผ่าน)\s*[:：]\s*(.+?)\s*$',
        normalized_text
    )

    if not link_match or not username_match or not password_match:
        return None

    return {
        "link": link_match.group(0).strip(),
        "username": username_match.group(1).strip(),
        "password": password_match.group(1).strip(),
    }


def upsert_shop_login_info(group_id, current_shop_name, login_info):
    try:
        sh = get_worksheet('Shops')
        all_rows = sh.get_all_values()

        found_row_index = None
        existing_name = ""
        existing_link = ""
        existing_username = ""
        existing_password = ""

        for i, row in enumerate(all_rows, start=1):
            if safe_cell(row, 0) == group_id:
                found_row_index = i
                existing_name = safe_cell(row, 1)
                existing_link = safe_cell(row, 2)
                existing_username = safe_cell(row, 3)
                existing_password = safe_cell(row, 4)
                break

        updated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        if not found_row_index:
            sh.append_row([
                group_id,
                current_shop_name,
                login_info["link"],
                login_info["username"],
                login_info["password"],
                updated_at,
            ])
            return "created"

        has_changed = False

        if existing_name != current_shop_name:
            sh.update_cell(found_row_index, 2, current_shop_name)
            has_changed = True
        if existing_link != login_info["link"]:
            sh.update_cell(found_row_index, 3, login_info["link"])
            has_changed = True
        if existing_username != login_info["username"]:
            sh.update_cell(found_row_index, 4, login_info["username"])
            has_changed = True
        if existing_password != login_info["password"]:
            sh.update_cell(found_row_index, 5, login_info["password"])
            has_changed = True

        if has_changed:
            sh.update_cell(found_row_index, 6, updated_at)
            return "updated"

        return "unchanged"
    except Exception as e:
        print(f"Error upserting shop login info: {e}")
        return "error"


def record_contract_in_sheet(group_id, current_shop_name, contract_name, today_str):
    try:
        sh = get_worksheet('Log')
        all_rows = sh.get_all_values()

        found_row_index = None
        current_contract_count = 0
        existing_names = []

        for i, row in enumerate(all_rows[1:]):
            if str(row[0]) == today_str and str(row[1]) == group_id:
                found_row_index = i + 2
                try:
                    current_contract_count = int(row[5]) if len(row) > 5 and row[5] else 0
                except Exception:
                    current_contract_count = 0

                try:
                    raw_names = str(row[6]) if len(row) > 6 else ""
                    existing_names = [n.strip() for n in raw_names.split(',') if n.strip()]
                except Exception:
                    existing_names = []
                break

        if contract_name in existing_names:
            print(f"Duplicate contract ignored: {contract_name}")
            return False

        existing_names.append(contract_name)
        new_names_str = ",".join(existing_names)

        if found_row_index:
            sh.update_cell(found_row_index, 6, current_contract_count + 1)
            sh.update_cell(found_row_index, 7, new_names_str)
            print(f"Contract updated: {contract_name}")
        else:
            sh.append_row([today_str, group_id, current_shop_name, 0, 0, 1, new_names_str])
            print(f"New contract record: {contract_name}")

        return True
    except Exception as e:
        print(f"Error recording contract: {e}")
        return False


def classify_message(text):
    normalized_text = text.lower().strip()

    for word in QUESTION_WORDS:
        if word in normalized_text:
            return None

    for word in APPROVE_KEYWORDS:
        if word in normalized_text:
            return 'approve'

    for word in RELEASE_KEYWORDS:
        if word in normalized_text:
            return 'release'

    return None






@app.route("/")
def home():
    return "Hello, Boss! I am awake and working."


@app.route("/callback", methods=['POST'])
def callback():
    signature = request.headers['X-Line-Signature']
    body = request.get_data(as_text=True)
    try:
        handler.handle(body, signature)
    except InvalidSignatureError:
        abort(400)
    return 'OK'


@handler.add(JoinEvent)
def handle_join(event):
    group_id = event.source.group_id
    group_name = sync_group_name(group_id)
    reply_msg = f"✅ บันทึกชื่อร้านเรียบร้อย:\n{group_name}\n\nเริ่มงานได้เลยครับ!"
    line_bot_api.reply_message(event.reply_token, TextSendMessage(text=reply_msg))


# ==========================================
# บันทึกรายชื่อสมาชิกใหม่ที่เข้ากลุ่ม / ออกจากกลุ่ม แบบเงียบๆ (ถูกกฎ LINE Messaging API)
# ==========================================
MEMBER_LOG_HEADERS = [
    "วัน-เวลาที่เข้า (เวลาไทย)",
    "ชื่อกลุ่ม",
    "Group ID",
    "ชื่อ LINE",
    "User ID",
    "รูปโปรไฟล์",
    "สถานะ",
    "วัน-เวลาที่ออก/โดนลบ (เวลาไทย)"
]

USER_CACHE_HEADERS = [
    "User ID",
    "ชื่อ LINE",
    "รูปโปรไฟล์",
    "อัปเดตล่าสุด (เวลาไทย)"
]

_user_cache = {}
_user_cache_loaded = False
_user_cache_pending = set()
_user_cache_lock = threading.Lock()


def get_user_cache_sheet():
    sh = get_or_create_worksheet(USER_CACHE_SHEET_NAME, headers=USER_CACHE_HEADERS)
    first_row = sh.row_values(1)
    if not first_row:
        sh.append_row(USER_CACHE_HEADERS)
    return sh


def _ensure_user_cache_loaded():
    global _user_cache_loaded
    if _user_cache_loaded:
        return
    with _user_cache_lock:
        if _user_cache_loaded:
            return
        try:
            sh = get_user_cache_sheet()
            rows = sh.get_all_values()
            for row in rows[1:]:
                uid = safe_cell(row, 0)
                name = safe_cell(row, 1)
                pic = safe_cell(row, 2)
                if uid and name:
                    _user_cache[uid] = {"name": name, "picture_url": pic}
            _user_cache_loaded = True
            print(f"Loaded {len(_user_cache)} users into UserCache")
        except Exception as e:
            print(f"Error loading UserCache: {e}")


def lookup_cached_user(user_id, member_log_rows=None):
    """ค้นหาชื่อและรูปโปรไฟล์จาก UserCache และประวัติกลุ่มอื่นใน MemberLog"""
    if not user_id:
        return "", ""
    _ensure_user_cache_loaded()
    info = _user_cache.get(user_id)
    if info and info.get("name"):
        return info["name"], info.get("picture_url", "")

    if member_log_rows:
        for idx in range(len(member_log_rows) - 1, 0, -1):
            row = member_log_rows[idx]
            row_uid = safe_cell(row, 4)
            row_name = safe_cell(row, 3)
            row_pic = safe_cell(row, 5)
            if row_uid == user_id and row_name and not row_name.startswith("ไม่ทราบชื่อ"):
                return row_name, row_pic

    return "", ""


def save_user_to_cache_async(user_id, display_name, picture_url=""):
    """บันทึกชื่อผู้ใช้ลงสมุดรายชื่อกลางแบบเบื้องหลัง (ถ้ายังไม่เคยบันทึก)"""
    if not user_id or not display_name or display_name.startswith("ไม่ทราบชื่อ"):
        return
    if _user_cache_loaded and user_id in _user_cache:
        return

    def _worker():
        try:
            _ensure_user_cache_loaded()
            with _user_cache_lock:
                if user_id in _user_cache:
                    return
                _user_cache[user_id] = {"name": display_name, "picture_url": picture_url or ""}
            sh = get_user_cache_sheet()
            sh.append_row([user_id, display_name, picture_url or "", get_th_time_str()])
            print(f"Cached user profile: {display_name} ({user_id})")
        except Exception as e:
            print(f"Error saving user to UserCache: {e}")

    threading.Thread(target=_worker, daemon=True).start()


def remember_group_users_async(group_id, user_ids):
    """แอบจำชื่อผู้ใช้จากกิจกรรมในกลุ่มแบบเบื้องหลัง ไม่กระทบงานหลัก"""
    if not group_id or not user_ids:
        return
    unique_ids = []
    for uid in user_ids:
        if uid and uid not in unique_ids:
            unique_ids.append(uid)
    if not unique_ids:
        return

    # ถ้าโหลด Cache แล้ว และรู้จักทุกคนในรายการแล้ว -> ข้ามทันที (0 ms)
    if _user_cache_loaded and all(uid in _user_cache or uid in _user_cache_pending for uid in unique_ids):
        return

    with _user_cache_lock:
        to_process = [
            uid for uid in unique_ids
            if (not _user_cache_loaded or uid not in _user_cache) and uid not in _user_cache_pending
        ]
        if not to_process:
            return
        for uid in to_process:
            _user_cache_pending.add(uid)

    def _worker():
        try:
            _ensure_user_cache_loaded()
            rows_to_append = []
            now_str = get_th_time_str()

            for uid in to_process:
                if uid in _user_cache:
                    continue
                try:
                    profile = line_bot_api.get_group_member_profile(group_id, uid)
                    display_name = (profile.display_name or "").strip()
                    picture_url = getattr(profile, 'picture_url', '') or ''
                    if display_name:
                        with _user_cache_lock:
                            if uid not in _user_cache:
                                _user_cache[uid] = {"name": display_name, "picture_url": picture_url}
                                rows_to_append.append([uid, display_name, picture_url, now_str])
                except Exception:
                    pass

            if rows_to_append:
                sh = get_user_cache_sheet()
                for row in rows_to_append:
                    sh.append_row(row)
                print(f"Auto-cached {len(rows_to_append)} user(s) from group {group_id}")
        except Exception as e:
            print(f"Error auto-caching group users: {e}")
        finally:
            with _user_cache_lock:
                for uid in to_process:
                    _user_cache_pending.discard(uid)

    threading.Thread(target=_worker, daemon=True).start()


def extract_mentioned_user_ids(message):
    """ดึง User ID ของคนที่ถูกแท็ก (@ชื่อ) ในข้อความ"""
    user_ids = []
    try:
        mention = getattr(message, 'mention', None)
        mentionees = getattr(mention, 'mentionees', None) if mention else None
        if mentionees:
            for m in mentionees:
                uid = getattr(m, 'user_id', '')
                if uid:
                    user_ids.append(uid)
    except Exception:
        pass
    return user_ids


def get_th_time_str():
    th_tz = datetime.timezone(datetime.timedelta(hours=7))
    return datetime.datetime.now(th_tz).strftime("%Y-%m-%d %H:%M:%S")


def send_telegram_alert(message):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = json.dumps({
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "disable_web_page_preview": True
        }).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except Exception as e:
        print(f"Error sending Telegram alert: {e}")


def get_member_log_sheet():
    sh = get_or_create_worksheet(MEMBER_LOG_SHEET_NAME, headers=MEMBER_LOG_HEADERS)
    first_row = sh.row_values(1)
    if not first_row:
        sh.append_row(MEMBER_LOG_HEADERS)
    elif len(first_row) < len(MEMBER_LOG_HEADERS):
        for col_idx in range(len(first_row), len(MEMBER_LOG_HEADERS)):
            sh.update_cell(1, col_idx + 1, MEMBER_LOG_HEADERS[col_idx])
    return sh


def log_joined_members(group_id, members):
    joined_time = get_th_time_str()
    group_name = sync_group_name(group_id)

    try:
        sh = get_member_log_sheet()
        all_rows = sh.get_all_values()

        for member in members:
            user_id = getattr(member, 'user_id', '')
            if not user_id:
                continue

            # เช็กประวัติย้อนหลังในชีตจาก User ID
            same_group_count = 0
            other_group_count = 0
            for row in all_rows[1:]:
                row_group_id = safe_cell(row, 2)
                row_user_id = safe_cell(row, 4)
                if row_user_id == user_id:
                    if row_group_id == group_id:
                        same_group_count += 1
                    else:
                        other_group_count += 1

            if same_group_count > 0:
                status = f"⚠️ กลับเข้ามาซ้ำ (ครั้งที่ {same_group_count + 1})"
            elif other_group_count > 0:
                status = f"เข้ากลุ่มใหม่ (เคยมีประวัติกลุ่มอื่น {other_group_count} ครั้ง)"
            else:
                status = "เข้ากลุ่มใหม่"

            try:
                profile = line_bot_api.get_group_member_profile(group_id, user_id)
                display_name = profile.display_name or "ไม่ระบุชื่อ"
                picture_url = getattr(profile, 'picture_url', '') or ''
            except LineBotApiError as e:
                print(f"Cannot fetch profile for {user_id} in {group_id}: {e}")
                display_name = "ไม่ทราบชื่อ (ดึงข้อมูลไม่ได้)"
                picture_url = ""
            except Exception as e:
                print(f"Unexpected error fetching profile for {user_id}: {e}")
                display_name = "ไม่ทราบชื่อ (ดึงข้อมูลไม่ได้)"
                picture_url = ""

            new_row = [
                joined_time,
                group_name,
                group_id,
                display_name,
                user_id,
                picture_url,
                status,
                ""
            ]
            sh.append_row(new_row)
            all_rows.append(new_row)
            save_user_to_cache_async(user_id, display_name, picture_url)
            print(f"Logged joined member: {display_name} ({user_id}) in {group_name} [{status}]")

            if "กลับเข้ามาซ้ำ" in status:
                alert_header = f"🚨⚠️ [กลับเข้ามาซ้ำ!] [{BOT_LABEL}]"
            else:
                alert_header = f"🟢➡️ [เข้ากลุ่ม] [{BOT_LABEL}]"
            tg_msg = (
                f"{alert_header}\n"
                f"🏠 กลุ่ม: {group_name}\n"
                f"👤 ชื่อ LINE: {display_name}\n"
                f"🆔 User ID: {user_id}\n"
                f"📌 สถานะ: {status}\n"
                f"🕒 เวลา: {joined_time}"
            )
            if picture_url:
                tg_msg += f"\n🖼️ รูปโปรไฟล์: {picture_url}"
            send_telegram_alert(tg_msg)

    except Exception as e:
        print(f"Error logging joined members: {e}")


def log_left_members(group_id, members):
    left_time = get_th_time_str()
    group_name = sync_group_name(group_id)

    try:
        sh = get_member_log_sheet()
        all_rows = sh.get_all_values()

        for member in members:
            user_id = getattr(member, 'user_id', '')
            if not user_id:
                continue

            # หาแถวล่าสุดของ user_id นี้ในกลุ่มนี้ (ไล่จากล่างขึ้นบน)
            target_row_index = None
            previous_status = ""
            for idx in range(len(all_rows) - 1, 0, -1):
                row = all_rows[idx]
                row_group_id = safe_cell(row, 2)
                row_user_id = safe_cell(row, 4)
                row_left_time = safe_cell(row, 7)
                if row_group_id == group_id and row_user_id == user_id and not row_left_time:
                    target_row_index = idx + 1
                    previous_status = safe_cell(row, 6)
                    break

            if target_row_index:
                if "กลับเข้ามาซ้ำ" in previous_status:
                    new_status = f"ออกจากกลุ่ม / โดนลบแล้ว (เดิม: {previous_status})"
                else:
                    new_status = "ออกจากกลุ่ม / โดนลบแล้ว"

                sh.update_cell(target_row_index, 7, new_status)
                sh.update_cell(target_row_index, 8, left_time)
                print(f"Updated left member: {user_id} in {group_name} at row {target_row_index}")
                left_display_name = safe_cell(all_rows[target_row_index - 1], 3)
                if not left_display_name or left_display_name.startswith("ไม่ทราบชื่อ"):
                    cached_name, cached_pic = lookup_cached_user(user_id, all_rows)
                    if cached_name:
                        left_display_name = cached_name
                        sh.update_cell(target_row_index, 4, cached_name)
                        if cached_pic:
                            sh.update_cell(target_row_index, 6, cached_pic)
                    else:
                        left_display_name = "ไม่ทราบชื่อ"
                if TELEGRAM_NOTIFY_ON_LEAVE:
                    send_telegram_alert(
                        f"🔴⬅️ [ออกจากกลุ่ม] [{BOT_LABEL}]\n"
                        f"🏠 กลุ่ม: {group_name}\n"
                        f"👤 ชื่อ LINE: {left_display_name}\n"
                        f"🆔 User ID: {user_id}\n"
                        f"📌 สถานะ: {new_status}\n"
                        f"🕒 เวลา: {left_time}"
                    )
            else:
                # กรณีเป็นคนที่อยู่ในกลุ่มก่อนเริ่มระบบบันทึก -> ค้นชื่อจากสมุดรายชื่อกลาง/กลุ่มอื่นก่อน
                cached_name, cached_pic = lookup_cached_user(user_id, all_rows)
                left_display_name = cached_name if cached_name else "ไม่ทราบชื่อ (เข้าก่อนเริ่มบันทึก)"
                new_row = [
                    "-",
                    group_name,
                    group_id,
                    left_display_name,
                    user_id,
                    cached_pic,
                    "ออกจากกลุ่ม / โดนลบแล้ว",
                    left_time
                ]
                sh.append_row(new_row)
                all_rows.append(new_row)
                print(f"Logged left member (no prior join record): {left_display_name} ({user_id}) in {group_name}")
                if TELEGRAM_NOTIFY_ON_LEAVE:
                    send_telegram_alert(
                        f"🔴⬅️ [ออกจากกลุ่ม] [{BOT_LABEL}]\n"
                        f"🏠 กลุ่ม: {group_name}\n"
                        f"👤 ชื่อ LINE: {left_display_name}\n"
                        f"🆔 User ID: {user_id}\n"
                        f"📌 สถานะ: ออกจากกลุ่ม / โดนลบแล้ว\n"
                        f"🕒 เวลา: {left_time}"
                    )

    except Exception as e:
        print(f"Error logging left members: {e}")


@handler.add(MemberJoinedEvent)
def handle_member_joined(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    members = event.joined.members if event.joined and event.joined.members else []
    if not members:
        return

    log_joined_members(group_id, members)


@handler.add(MemberLeftEvent)
def handle_member_left(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    members = event.left.members if event.left and event.left.members else []
    if not members:
        return

    log_left_members(group_id, members)


@handler.add(MessageEvent, message=FileMessage)
def handle_file(event):
    if event.source.type != 'group':
        return

    group_id = event.source.group_id
    sender_id = getattr(event.source, 'user_id', '')
    if sender_id:
        remember_group_users_async(group_id, [sender_id])

    file_name = event.message.file_name
    if not file_name.lower().endswith('.pdf'):
        return

    for keyword in IGNORE_FILE_KEYWORDS:
        if keyword in file_name:
            print(f"Ignored file (Blacklist): {file_name}")
            return

    if '_' in file_name:
        contract_name = file_name.split('_')[0].strip()
    else:
        contract_name = os.path.splitext(file_name)[0].strip()

    group_id = event.source.group_id
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    current_shop_name = sync_group_name(group_id)
    record_contract_in_sheet(group_id, current_shop_name, contract_name, today_str)


@handler.add(MessageEvent, message=TextMessage)
def handle_message(event):
    text = event.message.text.strip()
    if event.source.type != 'group':
        return

    group_id = event.source.group_id

    # แอบจำชื่อคนพิมพ์ + คนที่ถูกแท็ก (@) เก็บไว้ในสมุดรายชื่อกลางแบบเบื้องหลัง
    uids_to_remember = []
    sender_id = getattr(event.source, 'user_id', '')
    if sender_id:
        uids_to_remember.append(sender_id)
    uids_to_remember.extend(extract_mentioned_user_ids(event.message))
    if uids_to_remember:
        remember_group_users_async(group_id, uids_to_remember)
    today_str = datetime.date.today().strftime("%Y-%m-%d")
    current_shop_name = sync_group_name(group_id)

    login_info = extract_login_info(text)
    if login_info:
        upsert_shop_login_info(group_id, current_shop_name, login_info)
        return

    if "contract_signature.php" in text and "contract_code=" in text:
        match = re.search(r'contract_code=([^&\s]+)', text)
        if match:
            contract_name = match.group(1).strip()
            record_contract_in_sheet(group_id, current_shop_name, contract_name, today_str)
            return

    if "m-leasing.net/sign-application/" in text:
        match = re.search(r'sign-application/([^?\s]+)', text)
        if match:
            contract_name = match.group(1).strip()
            record_contract_in_sheet(group_id, current_shop_name, contract_name, today_str)
            return

    msg_type = classify_message(text)
    if not msg_type and text not in SUMMARY_COMMANDS:
        return

    if msg_type:
        try:
            sh = get_worksheet('Log')
            all_rows = sh.get_all_values()

            found_row_index = None
            current_approve = 0
            current_release = 0

            for i, row in enumerate(all_rows[1:]):
                if str(row[0]) == today_str and str(row[1]) == group_id:
                    found_row_index = i + 2

                    if row[2] != current_shop_name:
                        sh.update_cell(found_row_index, 3, current_shop_name)

                    try:
                        current_approve = int(row[3]) if row[3] else 0
                    except Exception:
                        current_approve = 0
                    try:
                        current_release = int(row[4]) if row[4] else 0
                    except Exception:
                        current_release = 0
                    break

            if found_row_index:
                if msg_type == 'approve':
                    sh.update_cell(found_row_index, 4, current_approve + 1)
                elif msg_type == 'release':
                    sh.update_cell(found_row_index, 5, current_release + 1)
            else:
                if msg_type == 'approve':
                    sh.append_row([today_str, group_id, current_shop_name, 1, 0, 0, ""])
                elif msg_type == 'release':
                    sh.append_row([today_str, group_id, current_shop_name, 0, 1, 0, ""])
        except Exception as e:
            print(f"Error writing to sheet: {e}")
        return

    try:
        sh = get_worksheet('Log')
        all_rows = sh.get_all_values()

        approve_count = 0
        release_count = 0
        contract_count = 0

        for row in all_rows[1:]:
            if str(row[0]) == today_str and str(row[1]) == group_id:
                try:
                    approve_count = int(row[3]) if row[3] else 0
                except Exception:
                    approve_count = 0
                try:
                    release_count = int(row[4]) if row[4] else 0
                except Exception:
                    release_count = 0
                try:
                    contract_count = int(row[5]) if len(row) > 5 and row[5] else 0
                except Exception:
                    contract_count = 0
                break

        msg = f"📊 สรุปยอดวันนี้ ({today_str})\n"
        msg += f"🏠 {current_shop_name}\n"
        msg += "------------------\n"
        msg += f"✅ อนุมัติ: {approve_count} เคส\n"
        msg += f"📦 ปล่อยเครื่อง: {release_count} เครื่อง\n"
        msg += f"📝 สัญญา: {contract_count} ฉบับ"
        line_bot_api.reply_message(event.reply_token, TextSendMessage(text=msg))
    except Exception:
        line_bot_api.reply_message(
            event.reply_token,
            TextSendMessage(text="เกิดข้อผิดพลาดในการดึงข้อมูลครับ")
        )


@app.route("/admin/sync-groups")
def admin_sync_groups():
    admin_token = os.environ.get("ADMIN_SYNC_TOKEN")
    if not admin_token:
        return "ADMIN_SYNC_TOKEN is not set", 500

    token = request.args.get("token")
    if not token or token != admin_token:
        return "403 Forbidden", 403

    try:
        start = int(request.args.get("start", 2))
        if start < 1:
            start = 1
    except ValueError:
        start = 2

    try:
        limit = int(request.args.get("limit", 10))
        if limit < 1:
            limit = 10
    except ValueError:
        limit = 10

    try:
        sh = get_worksheet('Shops')
        all_rows = sh.get_all_values()
    except Exception as e:
        return f"Error connecting to Google Sheets: {e}", 500

    total_rows = len(all_rows)
    processed_count = 0
    checked_count = 0
    updated_count = 0
    skipped_count = 0
    errors_count = 0
    error_details = []

    end_row = min(start + limit - 1, total_rows)

    for row_idx in range(start, end_row + 1):
        processed_count += 1
        row = all_rows[row_idx - 1]

        if row_idx == 1:
            # ข้ามแถวหัวตาราง
            skipped_count += 1
            continue

        if not row or not any(cell.strip() for cell in row):
            # ข้ามแถวว่าง
            skipped_count += 1
            continue

        group_id = row[0].strip()
        if not group_id:
            # ข้ามหากไม่มี group_id
            skipped_count += 1
            continue

        stored_name = row[1].strip() if len(row) > 1 else ""

        try:
            summary = line_bot_api.get_group_summary(group_id)
            current_line_name = summary.group_name

            if stored_name != current_line_name:
                sh.update_cell(row_idx, 2, current_line_name)
                updated_count += 1
            else:
                checked_count += 1
        except LineBotApiError as le:
            errors_count += 1
            error_details.append(f"Row {row_idx} ({group_id}): LineBotApiError: status_code={le.status_code}, message=\"{le.message}\"")
        except Exception as e:
            errors_count += 1
            error_details.append(f"Row {row_idx} ({group_id}): Exception: {e}")

    next_url = ""
    if end_row < total_rows:
        next_start = end_row + 1
        next_url = f"/admin/sync-groups?token={token}&start={next_start}&limit={limit}"

    output = []
    output.append("Group name sync completed.")
    output.append(f"Start row: {start}")
    output.append(f"Limit: {limit}")
    output.append(f"Processed: {processed_count} / {total_rows}")
    output.append(f"Checked: {checked_count}")
    output.append(f"Updated: {updated_count}")
    output.append(f"Skipped: {skipped_count}")
    output.append(f"Errors: {errors_count}")

    if error_details:
        output.append("\nError details:")
        for detail in error_details:
            output.append(detail)

    if next_url:
        output.append(f"\nNext URL: {next_url}")

    return "\n".join(output), 200, {'Content-Type': 'text/plain; charset=utf-8'}


@handler.default()
def handle_other_events(event):
    """แอบจำชื่อผู้ใช้ที่ส่งรูป/สติกเกอร์/วิดีโอ หรือกิจกรรมอื่นในกลุ่ม"""
    try:
        source = getattr(event, 'source', None)
        if getattr(source, 'type', '') == 'group':
            group_id = getattr(source, 'group_id', '')
            user_id = getattr(source, 'user_id', '')
            if group_id and user_id:
                remember_group_users_async(group_id, [user_id])
    except Exception as e:
        print(f"Error in default event user cache: {e}")


if __name__ == "__main__":
    app.run()
