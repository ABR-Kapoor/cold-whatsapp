import os
import time
import urllib.parse
import platform

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager

from utils import format_phone_number, substitute_template

PROFILE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "chrome_profile")

_MSG_SELECTORS = [
    'div[contenteditable="true"][data-tab="10"]',
    'div[contenteditable="true"][role="textbox"]',
    'footer div[contenteditable="true"]',
    'div[title="Type a message"]',
    'div[data-testid="conversation-compose-box-input"]',
]

_LOGGED_IN_SELECTOR = (
    '[data-testid="chat-list"], '
    '[data-testid="default-user"], '
    'div[aria-label="Chat list"], '
    '[data-testid="search"], '
    '[data-testid="intro-text"], '
    '[data-icon="chat"],'
    '#side'
)

def _build_driver() -> webdriver.Chrome:
    options = Options()
    
    # We remove background-networking disables etc. that crash newer Chromes
    # We don't use headless because WhatsApp Web requires scanning QR initially.
    # To run completely hidden after login, one would use --headless=new, but QR scanning needs UI for most users.
    # So we'll let it run minimized or just normal window.
    
    options.add_argument(f"--user-data-dir={PROFILE_DIR}")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_experimental_option("excludeSwitches", ["enable-automation"])
    options.add_experimental_option("useAutomationExtension", False)

    try:
        service = Service(ChromeDriverManager().install())
        driver = webdriver.Chrome(service=service, options=options)
    except Exception as e:
        raise RuntimeError(f"Failed to start Chrome: {e}. Close existing instances of Chrome using the same profile.") from e

    return driver


def _wait_for_login(driver: webdriver.Chrome, timeout: int = 180, qr_callback=None, status_cb=None):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if driver.find_elements(By.CSS_SELECTOR, _LOGGED_IN_SELECTOR):
                return
            time.sleep(5)
        except Exception:
            time.sleep(2)
    raise RuntimeError("WhatsApp login timed out. Make sure you scanned the QR code.")


def _find_message_box(driver: webdriver.Chrome, timeout: int):
    wait = WebDriverWait(driver, timeout)
    for selector in _MSG_SELECTORS:
        try:
            return wait.until(EC.element_to_be_clickable((By.CSS_SELECTOR, selector)))
        except Exception:
            continue
    raise RuntimeError("Message input box not found.")


class WhatsAppSender:
    def __init__(self, wait_time: int = 15, inter_message_delay: int = 5,
                 default_cc: str = "91", qr_timeout: int = 180):
        self.wait_time           = wait_time
        self.inter_message_delay = inter_message_delay
        self.default_cc          = default_cc
        self.qr_timeout          = qr_timeout
        self.driver              = None

    def _open_driver(self, status_cb=None, qr_callback=None):
        if self.driver is None:
            if status_cb:
                status_cb("🌐 Opening WhatsApp Web in Background Chrome…")
            self.driver = _build_driver()
            self.driver.set_window_position(-2000, -2000) # Move offscreen to simulate background
            self.driver.get("https://web.whatsapp.com")
            
            try:
                WebDriverWait(self.driver, 8).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, _LOGGED_IN_SELECTOR))
                )
                if status_cb:
                    status_cb("✅ Logged in!")
            except Exception:
                if status_cb:
                    status_cb("📷 Please scan WhatsApp QR code in the opened browser window!")
                self.driver.set_window_position(0, 0) # Bring back to let user scan
                _wait_for_login(self.driver, timeout=self.qr_timeout, qr_callback=qr_callback, status_cb=status_cb)
                self.driver.set_window_position(-2000, -2000) # Hide again after scan

    def close(self):
        if self.driver:
            try:
                self.driver.quit()
            except Exception:
                pass
            self.driver = None

    def send_single(self, phone: str, message: str, contact_name: str = "") -> dict:
        try:
            formatted   = format_phone_number(phone, self.default_cc)
            encoded_msg = urllib.parse.quote(message)
            url = f"https://web.whatsapp.com/send?phone={formatted}&text={encoded_msg}"

            # Only get() if current URL is different to avoid full browser reload loops when not strictly needed
            self.driver.execute_script(f"window.location.href = '{url}';")
            
            msg_box = _find_message_box(self.driver, max(self.wait_time, 5))
            
            msg_box.click()
            time.sleep(0.5)
            for line in message.split('\n'):
                msg_box.send_keys(line)
                msg_box.send_keys(Keys.SHIFT, Keys.ENTER)
            
            time.sleep(0.5)
            msg_box.send_keys(Keys.ENTER)
            time.sleep(1.5)

            return {"contact": contact_name, "number": formatted, "status": "sent", "error": ""}
        except Exception as exc:
            return {"contact": contact_name, "number": str(phone), "status": "failed", "error": str(exc)}

    def send_batch(self, df, template: str, progress_callback=None, status_cb=None, qr_callback=None) -> list:
        self._open_driver(status_cb=status_cb, qr_callback=qr_callback)
        results = []
        total   = len(df)
        try:
            for i, (_, row) in enumerate(df.iterrows()):
                message = substitute_template(template, row.to_dict())
                result  = self.send_single(
                    phone=row["mobile"],
                    message=message,
                    contact_name=str(row.get("name", "")),
                )
                results.append(result)
                if progress_callback:
                    progress_callback(i + 1, total, result)
                if i < total - 1:
                    time.sleep(self.inter_message_delay)
        finally:
            self.close()
        return results
