"""
Quick SMTP diagnostic — verifies Gmail SMTP credentials (STARTTLS 587 + SSL 465 fallback).
Usage: python test_smtp.py
"""
import os
import smtplib
import ssl
from email.message import EmailMessage
from dotenv import load_dotenv

load_dotenv()

smtp_email = (os.getenv("SMTP_EMAIL") or "").strip()
smtp_password = (os.getenv("SMTP_PASSWORD") or "").replace(" ", "").strip()
smtp_host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()

print(f"SMTP_HOST     : {smtp_host}")
print(f"SMTP_EMAIL    : {smtp_email}")
print(f"SMTP_PASSWORD : {'*' * len(smtp_password)} ({len(smtp_password)} chars)")

if not smtp_email or not smtp_password:
    print("\n❌ SMTP_EMAIL or SMTP_PASSWORD is empty in .env")
    raise SystemExit(1)

em = EmailMessage()
em.set_content("This is a test email from V Royals Studio SMTP diagnostic script.")
em["Subject"] = "V Royals Studio — SMTP Test"
em["From"] = smtp_email
em["To"] = smtp_email

ctx = ssl.create_default_context()


def try_starttls():
    print(f"\nConnecting to {smtp_host}:587 (STARTTLS) ...")
    with smtplib.SMTP(smtp_host, 587, timeout=20) as server:
        server.ehlo()
        server.starttls(context=ctx)
        server.ehlo()
        print("Logging in via 587 ...")
        server.login(smtp_email, smtp_password)
        print("Sending test email ...")
        server.send_message(em)


def try_ssl():
    print(f"\nConnecting to {smtp_host}:465 (SSL) ...")
    with smtplib.SMTP_SSL(smtp_host, 465, timeout=20, context=ctx) as server:
        print("Logging in via 465 ...")
        server.login(smtp_email, smtp_password)
        print("Sending test email ...")
        server.send_message(em)


try:
    try:
        try_starttls()
    except (smtplib.SMTPServerDisconnected, TimeoutError, OSError) as first_err:
        print(f"⚠️  Port 587 disconnected ({type(first_err).__name__}), trying SSL port 465 ...")
        try_ssl()

    print(f"\n✅ Success! Test email sent to {smtp_email}")
    print("Check your inbox.")
except smtplib.SMTPAuthenticationError as e:
    print(f"\n❌ Authentication failed: {e}")
    print("\nFix checklist:")
    print("  1. Enable 2-Step Verification on the Google account sending emails.")
    print("  2. Generate a fresh 16-character App Password at https://myaccount.google.com/apppasswords")
    print("  3. Update SMTP_PASSWORD in .env (and in Vercel Environment Variables).")
except Exception as e:
    print(f"\n❌ Error: {type(e).__name__}: {e}")
    print("\nTip: If your network/ISP blocks SMTP ports 587/465 or you are on a VPN/hotspot, try toggling VPN or testing another network.")
