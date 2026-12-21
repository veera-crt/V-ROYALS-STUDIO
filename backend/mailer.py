import html
import os
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage
from email.utils import formataddr
from backend.database import execute_query
from backend.security import is_safe_for_headers, is_valid_email


def _get_smtp_settings():
    email = (os.getenv("SMTP_EMAIL") or "").strip()
    password = (os.getenv("SMTP_PASSWORD") or "").replace(" ", "").strip()
    host = (os.getenv("SMTP_HOST") or "smtp.gmail.com").strip()
    port_raw = os.getenv("SMTP_PORT", "587")
    try:
        port = int(port_raw)
    except ValueError:
        port = 587
    use_ssl = os.getenv("SMTP_USE_SSL", "false").lower() == "true" or port == 465
    from_name = (os.getenv("SMTP_FROM_NAME") or "V Royals Studio").strip()
    return {
        "email": email,
        "password": password,
        "host": host,
        "port": port,
        "use_ssl": use_ssl,
        "from_name": from_name,
    }


def _log_email(recipient, subject, email_type, status, error_message=None):
    try:
        execute_query(
            """
            INSERT INTO email_logs (recipient, subject, email_type, status, error_message)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                str(recipient)[:255],
                str(subject)[:255],
                str(email_type)[:50],
                str(status)[:30],
                str(error_message)[:1000] if error_message else None,
            ),
        )
    except Exception:
        pass


def _wrap_html_email(title, subtitle, body_html, cta_label=None, cta_url=None, footer_note=None):
    year = datetime.now().year
    safe_title = html.escape(title)
    safe_sub = html.escape(subtitle)
    cta_block = ""
    if cta_label and cta_url:
        cta_block = f"""
        <div style="text-align:center;margin:32px 0 8px;">
          <a href="{html.escape(cta_url, quote=True)}"
             style="display:inline-block;background:linear-gradient(135deg,#f5c518 0%,#ff6b2c 100%);color:#050508;font-weight:700;text-decoration:none;padding:14px 28px;border-radius:999px;font-size:15px;">
             {html.escape(cta_label)}
          </a>
        </div>"""
    note_html = html.escape(footer_note or "Automated notification from V Royals Studio.")
    return f"""<!DOCTYPE html>
<html>
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"></head>
<body style="margin:0;padding:32px 16px;background-color:#050508;color:#f0f0f3;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <div style="max-width:600px;margin:0 auto;background:#0d0d14;border:1px solid rgba(255,255,255,0.1);border-radius:24px;overflow:hidden;box-shadow:0 24px 60px rgba(0,0,0,0.6);">
    <div style="height:3px;background:linear-gradient(90deg,#f5c518,#ff6b2c);"></div>
    <div style="padding:36px 32px;">
      <div style="text-align:center;margin-bottom:28px;">
        <div style="font-size:20px;font-weight:700;letter-spacing:0.06em;text-transform:uppercase;color:#f0f0f3;">
          V <span style="color:#f5c518;">Royals</span> Studio
        </div>
        <div style="font-size:11px;letter-spacing:0.25em;text-transform:uppercase;color:#8a8a9a;margin-top:6px;">{safe_sub}</div>
      </div>
      <h2 style="margin:0 0 16px;font-size:22px;color:#f0f0f3;font-weight:700;">{safe_title}</h2>
      <div style="font-size:15px;line-height:1.7;color:#c7c7d1;">
        {body_html}
      </div>
      {cta_block}
      <div style="height:1px;background:rgba(255,255,255,0.08);margin:32px 0 20px;"></div>
      <div style="text-align:center;font-size:12px;color:#5a5a6a;line-height:1.6;">
        {note_html}<br>
        © {year} V Royals Studio. All rights reserved.
      </div>
    </div>
  </div>
</body>
</html>"""


def send_email(recipient, subject, text_body, html_body=None, email_type="general", reply_to=None):
    """Send transactional email securely and log delivery result."""
    if not is_valid_email(recipient):
        return False, "Invalid recipient email address"
    if not is_safe_for_headers(subject):
        return False, "Invalid characters in email subject"
    if reply_to and (not is_valid_email(reply_to) or not is_safe_for_headers(reply_to)):
        reply_to = None

    cfg = _get_smtp_settings()
    if not cfg["email"] or not cfg["password"]:
        _log_email(recipient, subject, email_type, "dev_mode", "SMTP credentials not configured")
        return False, "SMTP credentials not configured"

    em = EmailMessage()
    em["Subject"] = subject.strip()
    em["From"] = formataddr((cfg["from_name"], cfg["email"]))
    em["To"] = recipient.strip().lower()
    if reply_to:
        em["Reply-To"] = reply_to.strip().lower()

    em.set_content(text_body)
    if html_body:
        em.add_alternative(html_body, subtype="html")

    context = ssl.create_default_context()

    def _send_via_ssl(host, port):
        with smtplib.SMTP_SSL(host, port, timeout=20, context=context) as server:
            server.login(cfg["email"], cfg["password"])
            server.send_message(em)

    def _send_via_starttls(host, port):
        with smtplib.SMTP(host, port, timeout=20) as server:
            server.ehlo()
            server.starttls(context=context)
            server.ehlo()
            server.login(cfg["email"], cfg["password"])
            server.send_message(em)

    try:
        if cfg["use_ssl"]:
            _send_via_ssl(cfg["host"], cfg["port"])
        else:
            try:
                _send_via_starttls(cfg["host"], cfg["port"])
            except (smtplib.SMTPServerDisconnected, TimeoutError, OSError):
                # Fallback to implicit SSL on port 465 if STARTTLS port 587 is dropped/blocked
                _send_via_ssl(cfg["host"], 465)
        _log_email(recipient, subject, email_type, "sent")
        return True, None
    except Exception as e:
        err_msg = f"{type(e).__name__}: {e}"
        _log_email(recipient, subject, email_type, "failed", err_msg)
        return False, err_msg


def send_otp_email(recipient, name, otp):
    safe_name = html.escape(name or "there")
    safe_otp = html.escape(str(otp))
    subject = "Your V Royals Studio Verification Code"
    text_body = (
        f"Hello {name},\n\n"
        f"Your V Royals Studio verification code is: {otp}\n"
        f"This code expires in 10 minutes.\n\n"
        f"Best regards,\nV Royals Studio"
    )
    body_html = f"""
      <p>Hi {safe_name},</p>
      <p>Use the one-time verification code below to confirm your email address:</p>
      <div style="margin:24px 0;padding:20px;background:#141420;border:1px solid rgba(245,197,24,0.35);border-radius:16px;text-align:center;">
        <span style="font-family:monospace;font-size:32px;font-weight:700;letter-spacing:0.28em;color:#f5c518;">{safe_otp}</span>
      </div>
      <p style="font-size:13px;color:#8a8a9a;">This code expires in 10 minutes. If you didn't request this, you can safely ignore this email.</p>
    """
    html_body = _wrap_html_email("Email Verification", "Security Code", body_html)
    return send_email(recipient, subject, text_body, html_body, email_type="otp")


def send_contact_alert_email(admin_email, name, client_email, service, budget, message):
    subject = f"New Project Inquiry from {name}"
    text_body = (
        f"New Verified Contact Form Submission\n\n"
        f"Name: {name}\nEmail: {client_email}\nService: {service or 'Not specified'}\n"
        f"Budget: {budget or 'Not specified'}\n\nMessage:\n{message}\n"
    )
    body_html = f"""
      <table style="width:100%;border-collapse:collapse;margin-bottom:20px;background:#141420;border-radius:12px;overflow:hidden;">
        <tr><td style="padding:10px 14px;color:#8a8a9a;font-size:13px;">Client</td><td style="padding:10px 14px;color:#f0f0f3;font-weight:600;">{html.escape(name)}</td></tr>
        <tr><td style="padding:10px 14px;color:#8a8a9a;font-size:13px;">Email</td><td style="padding:10px 14px;color:#f5c518;">{html.escape(client_email)}</td></tr>
        <tr><td style="padding:10px 14px;color:#8a8a9a;font-size:13px;">Service</td><td style="padding:10px 14px;color:#f0f0f3;">{html.escape(service or 'Not specified')}</td></tr>
        <tr><td style="padding:10px 14px;color:#8a8a9a;font-size:13px;">Budget</td><td style="padding:10px 14px;color:#22c55e;font-weight:600;">{html.escape(budget or 'Not specified')}</td></tr>
      </table>
      <div style="padding:16px;background:#141420;border-left:3px solid #f5c518;border-radius:8px;white-space:pre-line;color:#f0f0f3;">{html.escape(message)}</div>
    """
    html_body = _wrap_html_email("New Studio Lead", "Contact Alert", body_html)
    return send_email(admin_email, subject, text_body, html_body, email_type="contact_alert", reply_to=client_email)


def send_contact_confirmation_email(recipient, name, service, instagram_url="https://www.instagram.com/veerapandi_cybersecurity/"):
    subject = "We received your inquiry — V Royals Studio"
    ig_link = (instagram_url or "https://www.instagram.com/veerapandi_cybersecurity/").strip()
    text_body = (
        f"Hi {name},\n\n"
        f"Thank you for reaching out to V Royals Studio regarding {service or 'your project'}.\n"
        f"Our team has logged your inquiry and will reply within 24 hours.\n"
        f"Need a faster response (2-6h)? Message us directly on Instagram: {ig_link}\n\n"
        f"Best regards,\nV Royals Studio"
    )
    body_html = f"""
      <p>Hi {html.escape(name)},</p>
      <p>Thank you for contacting <strong>V Royals Studio</strong>. We've received your request for <strong style="color:#f5c518;">{html.escape(service or 'Digital Services')}</strong> and our team will respond within 24 hours.</p>
      <p style="font-size:13px;color:#8a8a9a;">Need a faster 2–6 hour response? Reach out directly on Instagram (<a href="{html.escape(ig_link, quote=True)}" style="color:#f5c518;text-decoration:none;">@veerapandi_cybersecurity</a>).</p>
    """
    html_body = _wrap_html_email(
        "Inquiry Received",
        "Client Confirmation",
        body_html,
        cta_label="Message on Instagram (2–6h Reply)",
        cta_url=ig_link,
    )
    return send_email(recipient, subject, text_body, html_body, email_type="contact_confirmation")


def send_inquiry_reply_email(recipient, client_name, subject, reply_message, staff_name="V Royals Studio"):
    text_body = f"Hi {client_name},\n\n{reply_message}\n\nBest regards,\n{staff_name}\nV Royals Studio"
    body_html = f"""
      <p>Hi {html.escape(client_name)},</p>
      <div style="padding:18px;background:#141420;border:1px solid rgba(255,255,255,0.08);border-radius:14px;white-space:pre-line;color:#f0f0f3;">{html.escape(reply_message)}</div>
      <p style="margin-top:18px;color:#8a8a9a;font-size:13px;">Replied by {html.escape(staff_name)} · V Royals Studio</p>
    """
    html_body = _wrap_html_email(subject, "Studio Response", body_html)
    return send_email(recipient, subject, text_body, html_body, email_type="inquiry_reply")


def send_invoice_email(recipient, name, product_title, base_amount, discount_amount, tax_amount, total_amount, payment_id, order_id, base_url, currency="₹", tax_rate=12):
    current_date = datetime.now().strftime("%B %d, %Y")
    vault_url = f"{base_url.rstrip('/')}/my-reels.html"
    subject = f"Invoice for {product_title} — V Royals Studio"
    text_body = (
        f"Hello {name},\n\n"
        f"Thank you for your purchase at V Royals Studio!\n"
        f"Product: {product_title}\n"
        f"Base Price: {currency}{base_amount:.2f}\n"
        f"Discount: -{currency}{discount_amount:.2f}\n"
        f"Tax ({tax_rate}%): {currency}{tax_amount:.2f}\n"
        f"Total Paid: {currency}{total_amount:.2f}\n"
        f"Payment ID: {payment_id}\n"
        f"Order ID: {order_id}\n\n"
        f"Access your vault items: {vault_url}\n"
    )
    discount_row = ""
    if discount_amount and float(discount_amount) > 0:
        discount_row = f"""
        <tr>
          <td style="padding:10px 0;color:#22c55e;border-bottom:1px solid rgba(255,255,255,0.06);">Promo Discount</td>
          <td style="padding:10px 0;text-align:right;color:#22c55e;border-bottom:1px solid rgba(255,255,255,0.06);">-{html.escape(currency)}{discount_amount:.2f}</td>
        </tr>"""
    body_html = f"""
      <p>Hi {html.escape(name or 'Client')},</p>
      <p>Your payment is confirmed and your digital asset has been unlocked in your private vault.</p>
      <table style="width:100%;border-collapse:collapse;margin:20px 0;font-size:14px;">
        <tr><td style="padding:6px 0;color:#8a8a9a;">Invoice Date</td><td style="padding:6px 0;text-align:right;color:#f0f0f3;">{current_date}</td></tr>
        <tr><td style="padding:6px 0;color:#8a8a9a;">Order ID</td><td style="padding:6px 0;text-align:right;color:#f0f0f3;font-family:monospace;">{html.escape(str(order_id))}</td></tr>
        <tr><td style="padding:6px 0;color:#8a8a9a;">Payment ID</td><td style="padding:6px 0;text-align:right;color:#f0f0f3;font-family:monospace;">{html.escape(str(payment_id))}</td></tr>
        <tr><td style="padding:6px 0;color:#8a8a9a;">Status</td><td style="padding:6px 0;text-align:right;color:#22c55e;font-weight:700;">PAID</td></tr>
      </table>
      <table style="width:100%;border-collapse:collapse;margin:20px 0;background:#141420;border-radius:14px;padding:16px;">
        <tr>
          <td style="padding:14px 16px;color:#f0f0f3;font-weight:700;border-bottom:1px solid rgba(255,255,255,0.06);">{html.escape(product_title)}</td>
          <td style="padding:14px 16px;text-align:right;color:#f5c518;font-weight:700;border-bottom:1px solid rgba(255,255,255,0.06);">{html.escape(currency)}{base_amount:.2f}</td>
        </tr>
        {discount_row}
        <tr>
          <td style="padding:10px 16px;color:#8a8a9a;border-bottom:1px solid rgba(255,255,255,0.06);">Tax ({tax_rate}%)</td>
          <td style="padding:10px 16px;text-align:right;color:#8a8a9a;border-bottom:1px solid rgba(255,255,255,0.06);">{html.escape(currency)}{tax_amount:.2f}</td>
        </tr>
        <tr>
          <td style="padding:14px 16px;color:#f0f0f3;font-weight:700;">Total Paid</td>
          <td style="padding:14px 16px;text-align:right;color:#f5c518;font-size:20px;font-weight:700;">{html.escape(currency)}{total_amount:.2f}</td>
        </tr>
      </table>
    """
    html_body = _wrap_html_email(
        "Official Payment Invoice",
        "Transaction Receipt",
        body_html,
        cta_label="Open My Vault",
        cta_url=vault_url,
    )
    return send_email(recipient, subject, text_body, html_body, email_type="invoice")


def send_access_granted_email(recipient, name, product_title, base_url):
    vault_url = f"{base_url.rstrip('/')}/my-reels.html"
    subject = f"Vault Access Unlocked: {product_title} — V Royals Studio"
    text_body = (
        f"Hi {name},\n\n"
        f"You have been granted private access to '{product_title}' in your V Royals Studio Vault.\n"
        f"Open your items here: {vault_url}\n"
    )
    body_html = f"""
      <p>Hi {html.escape(name or 'Client')},</p>
      <p>Your studio vault now includes full access to <strong style="color:#f5c518;">{html.escape(product_title)}</strong>.</p>
      <p>Sign in to download the source package, access setup guides, and track updates.</p>
    """
    html_body = _wrap_html_email(
        "Project Access Granted",
        "Client Vault",
        body_html,
        cta_label="Access Project Vault",
        cta_url=vault_url,
    )
    return send_email(recipient, subject, text_body, html_body, email_type="access_granted")


def send_password_reset_email(recipient, name, reset_url):
    subject = "Reset Your Password — V Royals Studio"
    text_body = (
        f"Hi {name},\n\n"
        f"We received a request to reset your V Royals Studio password.\n"
        f"Use this secure link within 15 minutes:\n{reset_url}\n\n"
        f"If you did not request this, please ignore this email.\n"
    )
    body_html = f"""
      <p>Hi {html.escape(name or 'there')},</p>
      <p>We received a request to reset the password for your V Royals Studio account.</p>
      <p style="font-size:13px;color:#8a8a9a;">This secure reset link is valid for 15 minutes and can only be used once.</p>
    """
    html_body = _wrap_html_email(
        "Password Reset Request",
        "Account Security",
        body_html,
        cta_label="Reset Password",
        cta_url=reset_url,
    )
    return send_email(recipient, subject, text_body, html_body, email_type="password_reset")


def send_test_email(recipient):
    subject = "V Royals Studio — SMTP Diagnostic Test"
    text_body = f"SMTP connection verified at {datetime.now().isoformat()}."
    body_html = "<p>Your V Royals Studio SMTP transport is configured and delivering transactional emails cleanly.</p>"
    html_body = _wrap_html_email("SMTP Test Successful", "System Diagnostics", body_html)
    return send_email(recipient, subject, text_body, html_body, email_type="smtp_test")
