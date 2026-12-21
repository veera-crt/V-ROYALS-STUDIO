import html
import os
import smtplib
import ssl
import time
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


def _wrap_html_email(title, subtitle, body_html, cta_label=None, cta_url=None, footer_note=None, extra_footer_html=None):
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
    extra_footer = extra_footer_html or ""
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
        {extra_footer}
        © {year} V Royals Studio. All rights reserved.
      </div>
    </div>
  </div>
</body>
</html>"""


def _open_smtp_connection(cfg):
    """Establish and authenticate an SMTP connection (STARTTLS 587 with SSL 465 fallback)."""
    context = ssl.create_default_context()

    def _connect_ssl(port):
        server = smtplib.SMTP_SSL(cfg["host"], port, timeout=20, context=context)
        server.login(cfg["email"], cfg["password"])
        return server

    def _connect_starttls(port):
        server = smtplib.SMTP(cfg["host"], port, timeout=20)
        server.ehlo()
        server.starttls(context=context)
        server.ehlo()
        server.login(cfg["email"], cfg["password"])
        return server

    if cfg["use_ssl"]:
        return _connect_ssl(cfg["port"])
    try:
        return _connect_starttls(cfg["port"])
    except (smtplib.SMTPServerDisconnected, TimeoutError, OSError):
        return _connect_ssl(465)


def _build_email_message(cfg, recipient, subject, text_body, html_body=None, reply_to=None, headers=None):
    em = EmailMessage()
    em["Subject"] = subject.strip()
    em["From"] = formataddr((cfg["from_name"], cfg["email"]))
    em["To"] = recipient.strip().lower()
    if reply_to:
        em["Reply-To"] = reply_to.strip().lower()
    if headers:
        for hk, hv in headers.items():
            if hk and hv and is_safe_for_headers(str(hk)) and is_safe_for_headers(str(hv)):
                em[str(hk)] = str(hv)
    em.set_content(text_body)
    if html_body:
        em.add_alternative(html_body, subtype="html")
    return em


def send_email(recipient, subject, text_body, html_body=None, email_type="general", reply_to=None, headers=None):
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

    em = _build_email_message(cfg, recipient, subject, text_body, html_body=html_body, reply_to=reply_to, headers=headers)
    try:
        with _open_smtp_connection(cfg) as server:
            server.send_message(em)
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


CAMPAIGN_SUBTITLES = {
    "feature_update": "New Feature Release",
    "promo_offer": "Exclusive Member Offer",
    "product_launch": "New Vault Release",
    "announcement": "Studio Update",
}


def build_campaign_email(
    recipient_name,
    headline,
    message,
    unsubscribe_url,
    preferences_url,
    campaign_type="announcement",
    cta_label=None,
    cta_url=None,
    promo_info=None,
    instagram_url="https://www.instagram.com/veerapandi_cybersecurity/",
):
    """Build compliant HTML & plain-text bodies for studio feature & promo broadcasts."""
    name_clean = (recipient_name or "there").strip() or "there"
    safe_name = html.escape(name_clean)
    subtitle = CAMPAIGN_SUBTITLES.get(campaign_type, "Studio Update")
    ig_link = (instagram_url or "https://www.instagram.com/veerapandi_cybersecurity/").strip()

    promo_text = ""
    promo_html = ""
    if promo_info and promo_info.get("code"):
        code = str(promo_info["code"]).strip().upper()
        disc = promo_info.get("discount_label") or ""
        min_note = promo_info.get("min_note") or ""
        promo_text = f"\nFeatured Promo Code: {code}" + (f" ({disc})" if disc else "") + (f" — {min_note}" if min_note else "") + "\n"
        promo_html = f"""
        <div style="margin:22px 0;padding:18px 20px;background:#141420;border:1px solid rgba(245,197,24,0.45);border-radius:16px;text-align:center;">
          <div style="font-size:11px;letter-spacing:0.2em;text-transform:uppercase;color:#8a8a9a;margin-bottom:6px;">Exclusive Promo Code</div>
          <div style="font-family:monospace;font-size:24px;font-weight:700;letter-spacing:0.18em;color:#f5c518;">{html.escape(code)}</div>
          {f'<div style="font-size:14px;font-weight:700;color:#22c55e;margin-top:6px;">{html.escape(disc)}</div>' if disc else ''}
          {f'<div style="font-size:12px;color:#8a8a9a;margin-top:4px;">{html.escape(min_note)}</div>' if min_note else ''}
        </div>"""

    paragraphs = [p.strip() for p in str(message or "").split("\n\n") if p.strip()]
    msg_html = "".join(
        f'<p style="margin:0 0 14px;">{html.escape(p).replace(chr(10), "<br>")}</p>'
        for p in paragraphs
    ) or f"<p>{html.escape(str(message or ''))}</p>"

    body_html = f"""
      <p style="margin:0 0 14px;">Hi {safe_name},</p>
      {msg_html}
      {promo_html}
    """

    extra_footer_html = f"""
      <div style="margin:6px 0 8px;">
        Support Instagram: <a href="{html.escape(ig_link, quote=True)}" style="color:#f5c518;text-decoration:none;">@veerapandi_cybersecurity</a>
      </div>
      <div style="margin:4px 0 10px;">
        <a href="{html.escape(preferences_url, quote=True)}" style="color:#8a8a9a;text-decoration:underline;">Manage Email Preferences</a>
        &nbsp;·&nbsp;
        <a href="{html.escape(unsubscribe_url, quote=True)}" style="color:#f5c518;text-decoration:underline;">Unsubscribe</a>
      </div>
    """

    html_body = _wrap_html_email(
        headline or "V Royals Studio Update",
        subtitle,
        body_html,
        cta_label=cta_label,
        cta_url=cta_url,
        footer_note="You received this email because you are subscribed to V Royals Studio product updates & offers.",
        extra_footer_html=extra_footer_html,
    )

    cta_text = f"\n{cta_label}: {cta_url}\n" if (cta_label and cta_url) else ""
    text_body = (
        f"Hi {name_clean},\n\n"
        f"{headline}\n\n"
        f"{message}\n"
        f"{promo_text}"
        f"{cta_text}\n"
        f"--- V Royals Studio · Support: {ig_link}\n"
        f"You received this email because you are subscribed to V Royals Studio updates.\n"
        f"Manage preferences: {preferences_url}\n"
        f"Unsubscribe: {unsubscribe_url}\n"
    )
    return text_body, html_body


def send_campaign_batch(
    recipients,
    subject,
    headline,
    message,
    campaign_type="announcement",
    cta_label=None,
    cta_url=None,
    promo_info=None,
    preferences_url="",
    instagram_url="https://www.instagram.com/veerapandi_cybersecurity/",
):
    """Send personalized compliant broadcast emails over a reused SMTP session."""
    if not is_safe_for_headers(subject):
        return 0, len(recipients), "Invalid characters in email subject"

    cfg = _get_smtp_settings()
    if not cfg["email"] or not cfg["password"]:
        for rec in recipients:
            _log_email(rec.get("email", ""), subject, f"campaign_{campaign_type}", "dev_mode", "SMTP credentials not configured")
        return 0, len(recipients), "SMTP credentials not configured"

    sent_count = 0
    failed_count = 0
    last_error = None
    server = None

    try:
        server = _open_smtp_connection(cfg)
        for idx, rec in enumerate(recipients):
            email_addr = (rec.get("email") or "").strip().lower()
            if not is_valid_email(email_addr):
                failed_count += 1
                _log_email(email_addr or "invalid", subject, f"campaign_{campaign_type}", "failed", "Invalid recipient email")
                continue

            unsub_url = rec["unsubscribe_url"]
            one_click_url = rec["one_click_url"]
            text_body, html_body = build_campaign_email(
                recipient_name=rec.get("full_name"),
                headline=headline,
                message=message,
                unsubscribe_url=unsub_url,
                preferences_url=preferences_url,
                campaign_type=campaign_type,
                cta_label=cta_label,
                cta_url=cta_url,
                promo_info=promo_info,
                instagram_url=instagram_url,
            )
            headers = {
                "List-Unsubscribe": f"<{one_click_url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
                "Precedence": "bulk",
            }
            em = _build_email_message(cfg, email_addr, subject, text_body, html_body=html_body, headers=headers)

            try:
                server.send_message(em)
                sent_count += 1
                _log_email(email_addr, subject, f"campaign_{campaign_type}", "sent")
            except (smtplib.SMTPServerDisconnected, smtplib.SMTPException, OSError) as send_err:
                # Try one clean reconnect if server closed keepalive connection mid-batch
                try:
                    try:
                        server.quit()
                    except Exception:
                        pass
                    server = _open_smtp_connection(cfg)
                    server.send_message(em)
                    sent_count += 1
                    _log_email(email_addr, subject, f"campaign_{campaign_type}", "sent")
                except Exception as retry_err:
                    failed_count += 1
                    last_error = f"{type(retry_err).__name__}: {retry_err}"
                    _log_email(email_addr, subject, f"campaign_{campaign_type}", "failed", last_error)

            if idx + 1 < len(recipients):
                time.sleep(0.05)
    except Exception as conn_err:
        last_error = f"{type(conn_err).__name__}: {conn_err}"
        processed = sent_count + failed_count
        remaining = max(0, len(recipients) - processed)
        if remaining > 0:
            failed_count += remaining
            for rec in recipients[processed:]:
                _log_email(rec.get("email", ""), subject, f"campaign_{campaign_type}", "failed", last_error)
    finally:
        if server is not None:
            try:
                server.quit()
            except Exception:
                pass

    return sent_count, failed_count, last_error
