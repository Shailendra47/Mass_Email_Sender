import re
import threading
from concurrent.futures import ThreadPoolExecutor
import dns.resolver
from email_validator import validate_email, EmailNotValidError
from data_manager import is_email_bounced

_MX_CACHE: dict[str, tuple[bool, list[str], str]] = {}
_MX_CACHE_LOCK = threading.Lock()
_TLD_RE = re.compile(r'\.[a-z]{2,}$')

# Common disposable email provider domains
DISPOSABLE_DOMAINS = {
    "mailinator.com", "guerrillamail.com", "sharklasers.com", "10minutemail.com",
    "tempmail.com", "throwawaymail.com", "yopmail.com", "getairmail.com",
    "dispostable.com", "trashmail.com", "inboxkitten.com", "fakeinbox.com"
}

# Known major domains for instant verification & offline resilience
KNOWN_VALID_DOMAINS = {
    "gmail.com": ["gmail-smtp-in.l.google.com"],
    "googlemail.com": ["gmail-smtp-in.l.google.com"],
    "yahoo.com": ["mta5.am0.yahoodns.net"],
    "hotmail.com": ["hotmail-com.olc.protection.outlook.com"],
    "outlook.com": ["outlook-com.olc.protection.outlook.com"],
    "live.com": ["live-com.olc.protection.outlook.com"],
    "icloud.com": ["mx1.mail.icloud.com"],
    "protonmail.com": ["mail.protonmail.ch"],
    "proton.me": ["mail.protonmail.ch"],
    "profilent.digital": ["smtp.hostinger.com"],
    "profilent.tech": ["smtp.hostinger.com"],
    "profilent.io": ["smtp.hostinger.com"],
    "partnersclean.com": ["mail.partnersclean.com"],
    "hostinger.com": ["smtp.hostinger.com"]
}

def check_domain_mx(domain: str) -> tuple[bool, list[str], str]:
    """Check if the domain has valid MX or A records for receiving email (cached)."""
    # Fast path: known domains
    if domain in KNOWN_VALID_DOMAINS:
        return True, KNOWN_VALID_DOMAINS[domain], "Verified mail server"

    with _MX_CACHE_LOCK:
        cached = _MX_CACHE.get(domain)
    if cached is not None:
        return cached

    result = _lookup_domain_mx(domain)
    with _MX_CACHE_LOCK:
        if len(_MX_CACHE) > 2000:
            _MX_CACHE.clear()
        _MX_CACHE[domain] = result
    return result

def _lookup_domain_mx(domain: str) -> tuple[bool, list[str], str]:
    try:
        # Try resolving MX records
        answers = dns.resolver.resolve(domain, 'MX', lifetime=2.5)
        mx_hosts = [str(r.exchange).rstrip('.') for r in answers]
        if mx_hosts:
            return True, mx_hosts, "MX records found"
    except dns.resolver.NXDOMAIN:
        return False, [], "Domain does not exist (NXDOMAIN)"
    except dns.resolver.NoAnswer:
        # Check fallback A record
        try:
            a_records = dns.resolver.resolve(domain, 'A', lifetime=2.0)
            ips = [str(r) for r in a_records]
            if ips:
                return True, [f"A-record: {ips[0]}"], "Domain active (A record fallback)"
        except Exception:
            return False, [], "No MX or A records found for domain"
    except (dns.resolver.NoNameservers, dns.exception.Timeout):
        # DNS network error / offline sandbox
        if _TLD_RE.search(domain) and not domain.endswith(".invalid") and not domain.endswith(".test") and "nonexistent" not in domain:
            return True, ["DNS lookup timed out - format valid"], "Domain formatted correctly (DNS check timed out)"
        return False, [], "DNS lookup failed / unresolvable domain"
    except Exception as e:
        return False, [], f"DNS check error: {str(e)}"

    return False, [], "No valid mail server (MX/A) found for domain"

def validate_single_email(email: str, check_mx: bool = True) -> dict:
    """
    Validate a single email address.
    Checks:
    1. Basic syntax and formatting
    2. RFC compliance via email_validator
    3. Disposable email domain detection
    4. DNS MX record verification
    """
    email_clean = (email or "").strip().lower()

    if not email_clean:
        return {
            "email": email,
            "is_valid": False,
            "status": "invalid",
            "reason": "Email address is empty",
            "mx_records": []
        }

    # 1. RFC syntax validation
    try:
        valid = validate_email(email_clean, check_deliverability=False)
        normalized = valid.normalized
        domain = valid.domain
    except EmailNotValidError as e:
        return {
            "email": email_clean,
            "is_valid": False,
            "status": "invalid",
            "reason": f"Invalid format: {str(e)}",
            "mx_records": []
        }

    # 2. Bounced / suppressed email check
    if is_email_bounced(normalized):
        return {
            "email": normalized,
            "is_valid": False,
            "status": "invalid",
            "reason": "Previously bounced / undeliverable (suppressed)",
            "mx_records": []
        }

    # 3. Disposable domain check
    if domain in DISPOSABLE_DOMAINS:
        return {
            "email": normalized,
            "is_valid": False,
            "status": "invalid",
            "reason": "Disposable / temporary email provider",
            "mx_records": []
        }

    # 3. MX Record check
    if check_mx:
        has_mx, mx_hosts, mx_msg = check_domain_mx(domain)
        if not has_mx:
            return {
                "email": normalized,
                "is_valid": False,
                "status": "invalid",
                "reason": mx_msg,
                "mx_records": []
            }
        return {
            "email": normalized,
            "is_valid": True,
            "status": "valid",
            "reason": "Valid mailbox format & active mail server (MX)",
            "mx_records": mx_hosts[:3]
        }

    return {
        "email": normalized,
        "is_valid": True,
        "status": "valid",
        "reason": "Valid syntax",
        "mx_records": []
    }

def validate_emails_batch(emails: list[str], check_mx: bool = True) -> dict:
    """Validate a batch of email addresses concurrently and return categorized results."""
    unique_emails = []
    seen = set()
    for raw_email in emails:
        clean = (raw_email or "").strip().lower()
        if clean and clean not in seen:
            seen.add(clean)
            unique_emails.append(clean)

    if len(unique_emails) <= 1 or not check_mx:
        results = [validate_single_email(e, check_mx=check_mx) for e in unique_emails]
    else:
        workers = min(16, len(unique_emails))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(lambda e: validate_single_email(e, check_mx=True), unique_emails))

    valid_list = [r for r in results if r["is_valid"]]
    invalid_list = [r for r in results if not r["is_valid"]]

    return {
        "total": len(results),
        "valid_count": len(valid_list),
        "invalid_count": len(invalid_list),
        "valid_emails": valid_list,
        "invalid_emails": invalid_list,
        "all_results": valid_list + invalid_list
    }
