"""Company Logo Validation, Canonicalization, and Online Discovery Service."""

from __future__ import annotations

import base64
import io
import ipaddress
import re
import socket
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse

import requests
from PIL import Image, ImageOps


MAX_LOGO_BYTES = 2 * 1024 * 1024  # 2 MB
MAX_LOGO_DIMENSION = 512
ONLINE_FETCH_TIMEOUT = 4.0
USER_AGENT = "EnterpriseConsolidationPortal/1.0 (+https://localhost)"

_DOMAIN_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}$")
_DATA_URL_RE = re.compile(r"^data:image/(?:png|jpeg|jpg|webp|gif);base64,([A-Za-z0-9+/=\s]+)$", re.IGNORECASE)


def normalize_domain(raw_domain: Optional[str]) -> Optional[str]:
    """Extracts and validates a safe public domain name (e.g., 'acme.com')."""
    val = str(raw_domain or "").strip().lower()
    if not val:
        return None
    if "://" in val:
        parsed = urlparse(val)
        host = (parsed.hostname or "").strip().lower()
    else:
        host = val.split("/")[0].split("?")[0].split("#")[0].split(":")[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or len(host) > 253:
        raise ValueError("Invalid website domain.")
    if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
        raise ValueError("Local or internal domains are not permitted.")
    if not _DOMAIN_RE.fullmatch(host):
        raise ValueError("Website domain must be a valid domain name (e.g. acme.com).")
    return host


def _is_safe_public_host(hostname: str) -> bool:
    """Blocks loopback, private, link-local, multicast, and reserved IPs (SSRF guard)."""
    clean_host = (hostname or "").strip().lower()
    if not clean_host or clean_host in ("localhost", "localhost.localdomain"):
        return False
    if clean_host.endswith((".local", ".internal", ".localhost")):
        return False
    try:
        ip_obj = ipaddress.ip_address(clean_host)
        return not (
            ip_obj.is_private
            or ip_obj.is_loopback
            or ip_obj.is_link_local
            or ip_obj.is_multicast
            or ip_obj.is_reserved
            or ip_obj.is_unspecified
        )
    except ValueError:
        pass

    try:
        addr_infos = socket.getaddrinfo(clean_host, None, proto=socket.IPPROTO_TCP)
    except Exception:
        return False
    if not addr_infos:
        return False
    for info in addr_infos:
        ip_str = info[4][0]
        try:
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                return False
        except ValueError:
            return False
    return True


def validate_safe_external_url(url: str) -> bool:
    """Verifies URL uses HTTPS and resolves only to public IP space."""
    try:
        parsed = urlparse(url.strip())
    except Exception:
        return False
    if parsed.scheme.lower() != "https":
        return False
    if not parsed.hostname:
        return False
    return _is_safe_public_host(parsed.hostname)


def process_logo_bytes(raw_bytes: bytes, min_dimension: int = 8) -> Tuple[bytes, int, int]:
    """Validates raw image bytes via Pillow, strips metadata, resizes to <=512px, and returns canonical PNG bytes."""
    if not raw_bytes:
        raise ValueError("Logo image payload is empty.")
    if len(raw_bytes) > MAX_LOGO_BYTES:
        raise ValueError("Logo image exceeds the maximum allowed size of 2 MB.")

    # Reject text/SVG/HTML payloads early
    head = raw_bytes[:512].lstrip().lower()
    if head.startswith(b"<svg") or head.startswith(b"<?xml") or head.startswith(b"<!doctype") or head.startswith(b"<html"):
        raise ValueError("Unsupported image format. Please upload a PNG, JPG, or WEBP image.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_probe:
            img_probe.verify()
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img.load()
            img = ImageOps.exif_transpose(img)
            w, h = img.size
            if w < min_dimension or h < min_dimension:
                raise ValueError(f"Logo image is too small ({w}x{h}px).")
            if w > 8192 or h > 8192:
                raise ValueError("Logo image dimensions exceed 8192px limit.")
            if img.mode not in ("RGBA", "RGB"):
                img = img.convert("RGBA")
            elif img.mode == "RGB":
                img = img.convert("RGBA")

            if w > MAX_LOGO_DIMENSION or h > MAX_LOGO_DIMENSION:
                img.thumbnail((MAX_LOGO_DIMENSION, MAX_LOGO_DIMENSION), Image.Resampling.LANCZOS)

            out_buf = io.BytesIO()
            img.save(out_buf, format="PNG", optimize=True)
            return out_buf.getvalue(), img.size[0], img.size[1]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"Invalid or corrupted image file: {exc}") from exc


def decode_logo_data_url(data_url: str) -> bytes:
    """Decodes and validates a base64 image data URL into canonical PNG bytes."""
    raw = str(data_url or "").strip()
    m = _DATA_URL_RE.fullmatch(raw)
    if not m:
        raise ValueError("Invalid logo image data payload.")
    try:
        decoded = base64.b64decode(m.group(1), validate=True)
    except Exception as exc:
        raise ValueError("Malformed base64 logo payload.") from exc
    png_bytes, _, _ = process_logo_bytes(decoded)
    return png_bytes


def encode_png_data_url(png_bytes: bytes) -> str:
    b64 = base64.b64encode(png_bytes).decode("ascii")
    return f"data:image/png;base64,{b64}"


def _fetch_safe_image_png(url: str) -> Optional[Tuple[bytes, int, int]]:
    """Safely fetches an HTTPS image URL and canonicalizes it as PNG bytes."""
    if not validate_safe_external_url(url):
        return None
    try:
        resp = requests.get(
            url,
            timeout=ONLINE_FETCH_TIMEOUT,
            headers={"User-Agent": USER_AGENT, "Accept": "image/png,image/jpeg,image/webp,image/*;q=0.8"},
            stream=True,
        )
        if resp.status_code != 200:
            return None
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "svg" in ctype or "html" in ctype or "text/" in ctype:
            return None
        chunks: List[bytes] = []
        total = 0
        for chunk in resp.iter_content(chunk_size=32768):
            if not chunk:
                continue
            total += len(chunk)
            if total > MAX_LOGO_BYTES:
                return None
            chunks.append(chunk)
        raw = b"".join(chunks)
        return process_logo_bytes(raw, min_dimension=16)
    except Exception:
        return None


def _domain_logo_candidates(domain: str, label: str, source: str) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    urls = [
        (f"https://logo.clearbit.com/{domain}?size=256", source),
        (f"https://www.google.com/s2/favicons?domain={domain}&sz=256", f"{source}_favicon"),
    ]
    for url, src_tag in urls:
        fetched = _fetch_safe_image_png(url)
        if fetched:
            png_bytes, w, h = fetched
            results.append({
                "id": f"{domain}_{src_tag}",
                "name": label,
                "domain": domain,
                "source": src_tag,
                "width": w,
                "height": h,
                "preview_data_url": encode_png_data_url(png_bytes),
            })
            break
    return results


def search_online_logos(
    company_name: str,
    website_domain: Optional[str] = None,
    max_results: int = 5,
) -> List[Dict[str, Any]]:
    """Searches public brand/logo endpoints and returns validated PNG candidates for disambiguation."""
    clean_name = str(company_name or "").strip()
    norm_domain = normalize_domain(website_domain) if website_domain else None

    candidates: List[Dict[str, Any]] = []
    seen_domains: set = set()
    seen_hashes: set = set()

    def _add_candidate(item: Dict[str, Any]) -> None:
        dom = (item.get("domain") or "").lower()
        du = item.get("preview_data_url") or ""
        if dom and dom in seen_domains:
            return
        if du in seen_hashes:
            return
        if dom:
            seen_domains.add(dom)
        seen_hashes.add(du)
        candidates.append(item)

    # 1. Direct domain hint first (highest precision)
    if norm_domain:
        for item in _domain_logo_candidates(norm_domain, clean_name or norm_domain, "domain"):
            _add_candidate(item)

    # 2. Clearbit Autocomplete for multi-company disambiguation
    if clean_name and len(candidates) < max_results:
        suggest_url = f"https://autocomplete.clearbit.com/v1/companies/suggest?query={quote_plus(clean_name)}"
        if validate_safe_external_url(suggest_url):
            try:
                resp = requests.get(suggest_url, timeout=ONLINE_FETCH_TIMEOUT, headers={"User-Agent": USER_AGENT})
                if resp.status_code == 200:
                    items = resp.json()
                    if isinstance(items, list):
                        for entry in items[: max_results * 2]:
                            if len(candidates) >= max_results:
                                break
                            if not isinstance(entry, dict):
                                continue
                            dom = str(entry.get("domain") or "").strip().lower()
                            title = str(entry.get("name") or dom or clean_name).strip()
                            logo_url = str(entry.get("logo") or "").strip()
                            if dom in seen_domains:
                                continue
                            fetched = _fetch_safe_image_png(logo_url) if logo_url else None
                            if not fetched and dom:
                                for alt_item in _domain_logo_candidates(dom, title, "clearbit"):
                                    _add_candidate(alt_item)
                                continue
                            if fetched:
                                png_bytes, w, h = fetched
                                _add_candidate({
                                    "id": f"cb_{dom or len(candidates)}",
                                    "name": title,
                                    "domain": dom,
                                    "source": "online",
                                    "width": w,
                                    "height": h,
                                    "preview_data_url": encode_png_data_url(png_bytes),
                                })
            except Exception:
                pass

    # 3. Wikipedia PageImages fallback (useful for large conglomerates / entities)
    if clean_name and len(candidates) < max_results:
        wiki_url = (
            "https://en.wikipedia.org/w/api.php?action=query&generator=search"
            f"&gsrsearch={quote_plus(clean_name + ' company')}&gsrlimit=3"
            "&prop=pageimages&pithumbsize=256&format=json"
        )
        if validate_safe_external_url(wiki_url):
            try:
                resp = requests.get(wiki_url, timeout=ONLINE_FETCH_TIMEOUT, headers={"User-Agent": USER_AGENT})
                if resp.status_code == 200:
                    pages = ((resp.json() or {}).get("query") or {}).get("pages") or {}
                    for pid, pinfo in pages.items():
                        if len(candidates) >= max_results:
                            break
                        thumb = ((pinfo or {}).get("thumbnail") or {}).get("source") or ""
                        title = str((pinfo or {}).get("title") or clean_name).strip()
                        if not thumb:
                            continue
                        fetched = _fetch_safe_image_png(thumb)
                        if fetched:
                            png_bytes, w, h = fetched
                            _add_candidate({
                                "id": f"wiki_{pid}",
                                "name": title,
                                "domain": "wikipedia.org",
                                "source": "wikipedia",
                                "width": w,
                                "height": h,
                                "preview_data_url": encode_png_data_url(png_bytes),
                            })
            except Exception:
                pass

    return candidates[:max_results]
