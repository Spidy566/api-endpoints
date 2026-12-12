"""
---------------------------------------------------------------------------
Commit History
---------------------------------------------------------------------------
Description                              | Date       | Developer
---------------------------------------------------------------------------
Added Fresa Chat blog-grounded support   | 12-12-2026 | vishal
Support txt, json, xml in ai endpoints   | 04-08-2026 | vishal
Added inline Office-to-PDF conversion    | 07-07-2026 | vishal
Added Google GenAI SDK extraction logic  | 11-05-2026 | vishal
Increased the openai api timeout         | 26-02-2026 | vishal
Implemented dynamic document extraction  | 03-02-2026 | vishal
Added Bill of Lading extraction logic    | 07-01-2026 | vishal
Added Business Card (VC) scanning logic  | 02-10-2025 | dhremagi
Initial OpenAI Vision processing logic   | 13-06-2025 | senthil
---------------------------------------------------------------------------
"""
import requests
import json
import base64
from openai import OpenAI, APIError
from openai.types.chat import (
    ChatCompletionMessageParam,
    ChatCompletionSystemMessageParam,
    ChatCompletionUserMessageParam,
    ChatCompletionContentPartParam,
    ChatCompletionContentPartTextParam,
    ChatCompletionContentPartImageParam
)
from google import genai
from google.genai import types, errors
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

from typing import Dict, Any, List
from core.config import logger
from modules.ai import utils, prompts


def process_with_openai(api_key: str, model: str, prompt_header: str, prompt_details: str,
                        base64_content: str, api_token: str, temperature: float,
                        top_p: float, timeout: int) -> Dict[str, Any]:
    """Process document with OpenAI Vision API"""
    try:
        full_prompt = ""
        if prompt_header and prompt_details:
            full_prompt = f"{prompt_header}\n\n{prompt_details}"
        elif prompt_header:
            full_prompt = prompt_header
        elif prompt_details:
            full_prompt = prompt_details

        if not full_prompt.strip():
            return {"success": False, "error": "No prompt provided"}

        try:
            decoded_size = len(base64.b64decode(base64_content, validate=True))
            if decoded_size > 20 * 1024 * 1024:
                return {"success": False, "error": "File too large (>20MB)"}
        except Exception as b64_err:
            return {"success": False, "error": f"Invalid base64: {str(b64_err)}"}

        try:
            file_format = utils.detect_and_validate_format(base64_content)

            if file_format == "pdf":
                converted_images = utils.convert_pdf_to_jpeg(base64_content)
                file_format = "jpeg"
            else:
                converted_images = [base64_content]

        except ValueError as val_err:
            return {"success": False, "error": str(val_err)}
        except Exception as fmt_err:
            return {"success": False, "error": f"File processing failed: {str(fmt_err)}"}

        content: List[Dict[str, Any]] = [{"type": "text", "text": full_prompt}]

        for i, image_base64 in enumerate(converted_images):
            content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/{file_format};base64,{image_base64}",
                    "detail": "high"
                }
            })
            logger.info(f"Added image {i + 1}/{len(converted_images)} to request")

        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}
        payload: Dict[str, Any] = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": content
            }],
            "max_completion_tokens": int(api_token),
        }
        if model.startswith(("gpt-4", "gpt-3.5")):
            payload["temperature"] = temperature
            payload["top_p"] = top_p

        logger.info(f"Sending request to OpenAI with {len(converted_images)} images")

        response = requests.post("https://api.openai.com/v1/chat/completions",
                                 headers=headers, json=payload, timeout=timeout)

        if response.status_code == 200:
            result = response.json()

            if 'choices' not in result or len(result['choices']) == 0:
                return {"success": False, "error": "Invalid API response structure"}

            ai_response = result['choices'][0]['message']['content']
            logger.info(f"AI Response length: {len(ai_response) if ai_response else 0}")

            if not ai_response or not ai_response.strip():
                return {"success": False, "error": "AI returned empty response"}

            cleaned_response = ai_response.strip()

            if cleaned_response.startswith('```json'):
                cleaned_response = cleaned_response[7:]
            if cleaned_response.startswith('```'):
                cleaned_response = cleaned_response[3:]
            if cleaned_response.endswith('```'):
                cleaned_response = cleaned_response[:-3]

            cleaned_response = cleaned_response.strip()

            try:
                parsed_json = json.loads(cleaned_response)

                return {
                    "success": True,
                    "extracted_data": parsed_json
                }

            except json.JSONDecodeError as json_err:
                logger.error(f"JSON Parse Error: {str(json_err)}")
                logger.error(f"Raw AI Response: {ai_response[:500]}")
                return {
                    "success": False,
                    "error": f"JSON parsing failed: {str(json_err)}",
                    "raw_response": ai_response[:500]
                }

        error_map = {
            429: "Rate limit exceeded",
            400: "Bad request - check parameters",
            401: "Invalid API key",
            403: "Insufficient permissions",
            500: "OpenAI server error"
        }

        return {"success": False, "error": error_map.get(response.status_code, f"API error: {response.status_code}")}

    except requests.exceptions.Timeout:
        return {"success": False, "error": "Request timeout"}
    except requests.exceptions.ConnectionError:
        return {"success": False, "error": "Connection error"}
    except Exception as gen_err:
        return {"success": False, "error": f"Processing error: {str(gen_err)}"}


def scan_vc_with_vision(api_key: str, base64_file: str, model: str) -> Dict[str, Any]:
    """Extracts both raw text and parsed data from a VC using OpenAI Vision."""
    try:
        clean_b64 = utils.extract_base64_content(base64_file)
        if not clean_b64:
            return {"success": False, "error": "Invalid base64 provided"}

        try:
            base64_images = utils.extract_image(clean_b64)
        except Exception as conv_err:
            return {"success": False, "error": f"Image/PDF Conversion failed: {str(conv_err)}"}

        if not base64_images:
            return {"success": False, "error": "Could not extract images from input"}

        vision_content: List[Dict[str, Any]] = [
            {"type": "text", "text": prompts.VC_SCAN_USER_PROMPT}
        ]

        for img_b64 in base64_images:
            vision_content.append({
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{img_b64}", "detail": "high"}
            })

        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                prompts.VC_SCAN_SYSTEM_PROMPT,
                {"role": "user", "content": vision_content}
            ],
            "max_completion_tokens": 2048,
        }
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"}

        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers=headers, json=payload, timeout=120
        )

        if response.status_code != 200:
            return {"success": False, "error": f"OpenAI Error {response.status_code}: {response.text}"}

        result = response.json()
        ai_response_content = result.get('choices', [{}])[0].get('message', {}).get('content', '{}')

        try:
            data = json.loads(ai_response_content)
            if "raw_text" in data and "parsed_data" in data:
                return {"success": True, "data": data}
            else:
                return {"success": False, "error": "AI response missing required keys.", "raw": ai_response_content}
        except json.JSONDecodeError as json_err:
            return {"success": False, "error": f"JSON Parse Error: {json_err}", "raw": ai_response_content}

    except Exception as e:
        logger.error(f"VC Vision Extraction Error: {e}")
        return {"success": False, "error": str(e)}


def extract_bl_data(api_key: str, base64_file: str, model: str) -> Dict[str, Any]:
    """Bill of Lading Extraction"""
    try:
        try:
            clean_b64 = utils.extract_base64_content(base64_file)
            if not clean_b64:
                return {"success": False, "error": "Invalid base64 provided"}

            base64_images = utils.extract_image(clean_b64)
        except Exception as conv_err:
            return {"success": False, "error": f"PDF Conversion failed: {str(conv_err)}"}

        if not base64_images:
            return {"success": False, "error": "Could not extract images from PDF"}

        vision_content: List[Dict[str, Any]] = [
            {"type": "text", "text": prompts.BL_EXTRACTION_USER}
        ]

        for img_b64 in base64_images:
            vision_content.append({
                "type": "image_url",
                "image_url": {
                    "url": f"data:image/jpeg;base64,{img_b64}",
                    "detail": "high"
                }
            })

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": prompts.BL_EXTRACTION_SYSTEM},
                {"role": "user", "content": vision_content}
            ],
            "max_completion_tokens": 4096,
        }

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}"
        }

        response = requests.post(
            "https://api.openai.com/v1/chat/completions",
            headers=headers,
            json=payload,
            timeout=180
        )

        if response.status_code != 200:
            return {"success": False, "error": f"OpenAI Error {response.status_code}: {response.text}"}

        result = response.json()

        if 'choices' not in result or not result['choices']:
            return {"success": False, "error": "No choices returned from OpenAI"}

        ai_response = result['choices'][0]['message']['content'].strip()

        if "```json" in ai_response:
            ai_response = ai_response.split("```json")[1].split("```")[0].strip()
        elif "```" in ai_response:
            ai_response = ai_response.split("```")[1].split("```")[0].strip()

        try:
            bl_data = json.loads(ai_response)
            return {"success": True, "extracted_bl": bl_data}
        except json.JSONDecodeError as json_err:
            return {"success": False, "error": f"JSON Parse Error: {json_err}", "raw": ai_response}

    except Exception as e:
        logger.error(f"BL Extraction Error: {e}")
        return {"success": False, "error": str(e)}

def extract_document(api_key: str, base64_file: str, model: str, system_prompt_b64: str, user_prompt_b64: str) -> Dict[str, Any]:
    """
    Generic extraction using dynamic prompts.
    """
    try:
        system_prompt = utils.decode_base64_string(system_prompt_b64)
        user_prompt = utils.decode_base64_string(user_prompt_b64)

        if not system_prompt or not user_prompt:
            return {"success": False, "error": "Invalid Base64 prompts provided. Could not decode."}

        clean_b64 = utils.extract_base64_content(base64_file)
        if not clean_b64:
            return {"success": False, "error": "Invalid base64 provided"}

        raw_bytes = base64.b64decode(clean_b64)

        # Compile EML / MSG (including all attachments) into a single PDF first
        email_format = utils.detect_email_format(raw_bytes)
        if email_format in ("eml", "msg"):
            logger.info(f"Detected Email format: {email_format.upper()}. Compiling email and attachments to PDF...")
            try:
                from modules.documents.services import convert_single_file_to_pdf
                mimetype = "message/rfc822" if email_format == "eml" else "application/vnd.ms-outlook"
                raw_bytes = convert_single_file_to_pdf(raw_bytes, f"email.{email_format}", mimetype)
                clean_b64 = base64.b64encode(raw_bytes).decode("utf-8")
            except Exception as email_err:
                logger.error(f"Failed Email-to-PDF pre-processing: {email_err}")
                return {"success": False, "error": f"Failed to pre-process {email_format.upper()}: {str(email_err)}"}

        # Format detection for text layouts
        is_text, ext_type = utils.detect_text_format(raw_bytes)

        if is_text:
            logger.info(f"Detected Text document format: {ext_type.upper()}. Processing natively...")
            file_text = raw_bytes.decode('utf-8', errors='ignore')

            # Embed text content directly to maximize performance and avoid OCR failures
            structured_user_prompt = (
                f"{user_prompt}\n\n"
                f"--- ATTACHED {ext_type.upper()} DOCUMENT START ---\n"
                f"{file_text}\n"
                f"--- ATTACHED {ext_type.upper()} DOCUMENT END ---"
            )

            client = OpenAI(api_key=api_key)
            messages: List[ChatCompletionMessageParam] = [
                ChatCompletionSystemMessageParam(role="system", content=system_prompt),
                ChatCompletionUserMessageParam(role="user", content=structured_user_prompt)
            ]

            response = client.chat.completions.create(
                model=model,
                messages=messages,
                timeout=180
            )
            ai_response = response.choices[0].message.content.strip()
        else:
            # Keep existing Vision processing logic for PDF, Images, Word, and Excel
            detected_format = utils.detect_office_format(raw_bytes)

            if detected_format in ["docx", "doc", "xlsx", "xls"]:
                logger.info(f"Detected Office Document layout: {detected_format.upper()}. Compiling to PDF first...")
                try:
                    pdf_bytes = utils.convert_office_to_pdf_unoconv(raw_bytes, detected_format)
                    clean_b64 = base64.b64encode(pdf_bytes).decode('utf-8')
                except Exception as conv_err:
                    logger.error(f"Failed Office-to-PDF pre-processing: {conv_err}")
                    return {"success": False, "error": f"Failed to pre-process {detected_format.upper()}: {str(conv_err)}"}

            try:
                base64_images = utils.extract_image(clean_b64)
            except Exception as conv_err:
                return {"success": False, "error": f"PDF Conversion failed: {str(conv_err)}"}

            if not base64_images:
                return {"success": False, "error": "Could not extract images from PDF"}

            vision_content: List[ChatCompletionContentPartParam] = [
                ChatCompletionContentPartTextParam(type="text", text=user_prompt)
            ]

            for img_b64 in base64_images:
                if not img_b64:
                    continue

                if isinstance(img_b64, bytes):
                    img_b64 = img_b64.decode('utf-8')

                img_b64 = img_b64.strip()

                if img_b64.startswith("data:"):
                    final_url = img_b64
                else:
                    if img_b64.startswith("iVBOR"):
                        mime_type = "image/png"
                    elif img_b64.startswith("/9j/"):
                        mime_type = "image/jpeg"
                    elif img_b64.startswith("R0lGOD"):
                        mime_type = "image/gif"
                    elif img_b64.startswith("UklGR"):
                        mime_type = "image/webp"
                    else:
                        mime_type = "image/jpeg"

                    final_url = f"data:{mime_type};base64,{img_b64}"

                vision_content.append(
                    ChatCompletionContentPartImageParam(
                        type="image_url",
                        image_url={
                            "url": final_url,
                            "detail": "high"
                        }
                    )
                )

            client = OpenAI(api_key=api_key)

            messages: List[ChatCompletionMessageParam] = [
                ChatCompletionSystemMessageParam(role="system", content=system_prompt),
                ChatCompletionUserMessageParam(role="user", content=vision_content)
            ]

            response = client.chat.completions.create(
                model=model,
                messages=messages,
                timeout=180
            )

            ai_response = response.choices[0].message.content.strip()

        try:
            extracted_data = json.loads(ai_response)
            cleaned_data = utils.clean_json_newlines(extracted_data)
            return {"success": True, "extracted_data": cleaned_data}
        except json.JSONDecodeError:
            if "```json" in ai_response:
                ai_response = ai_response.split("```json")[1].split("```")[0].strip()
            elif "```" in ai_response:
                ai_response = ai_response.split("```")[1].split("```")[0].strip()

            try:
                extracted_data = json.loads(ai_response)
                return {"success": True, "extracted_data": extracted_data}
            except json.JSONDecodeError as json_err:
                return {"success": False, "error": f"JSON Parse Error: {json_err}", "raw": ai_response}

    except APIError as api_err:
        logger.error(f"OpenAI API Error: {api_err}")
        return {"success": False, "error": f"OpenAI API Error: {str(api_err)}"}
    except Exception as e:
        logger.error(f"Generic Doc Error: {e}")
        return {"success": False, "error": str(e)}


def extract_with_gemini(api_key: str, base64_file: str, model_name: str, system_prompt_b64: str,
                        user_prompt_b64: str) -> Dict[str, Any]:
    """
    Extract structured JSON data from a document using the new Google GenAI SDK.
    Supports Docx, Doc, Xlsx, Xls, PDF, Images, TXT, JSON, and XML.
    """
    try:
        system_prompt = utils.decode_base64_string(system_prompt_b64)
        user_prompt = utils.decode_base64_string(user_prompt_b64)

        if not system_prompt or not user_prompt:
            return {"success": False, "error": "Invalid Base64 prompts provided. Could not decode."}

        clean_b64 = utils.extract_base64_content(base64_file)
        if not clean_b64:
            return {"success": False, "error": "Invalid base64 provided"}

        raw_bytes = base64.b64decode(clean_b64)

        # Compile EML / MSG (including all attachments) into a single PDF first
        email_format = utils.detect_email_format(raw_bytes)
        if email_format in ("eml", "msg"):
            logger.info(f"Detected Email format: {email_format.upper()}. Compiling email and attachments to PDF...")
            try:
                from modules.documents.services import convert_single_file_to_pdf
                mimetype = "message/rfc822" if email_format == "eml" else "application/vnd.ms-outlook"
                raw_bytes = convert_single_file_to_pdf(raw_bytes, f"email.{email_format}", mimetype)
                clean_b64 = base64.b64encode(raw_bytes).decode("utf-8")
            except Exception as email_err:
                logger.error(f"Failed Email-to-PDF pre-processing: {email_err}")
                return {"success": False, "error": f"Failed to pre-process {email_format.upper()}: {str(email_err)}"}

        # Format detection for text layouts
        is_text, ext_type = utils.detect_text_format(raw_bytes)

        client = genai.Client(api_key=api_key)

        if is_text:
            logger.info(f"Detected Text document format: {ext_type.upper()}. Processing natively...")
            file_text = raw_bytes.decode('utf-8', errors='ignore')

            structured_user_prompt = (
                f"{user_prompt}\n\n"
                f"--- ATTACHED {ext_type.upper()} DOCUMENT START ---\n"
                f"{file_text}\n"
                f"--- ATTACHED {ext_type.upper()} DOCUMENT END ---"
            )

            config = types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=0.0
            )

            logger.info(f"Sending native text request to Gemini ({model_name})")

            response = client.models.generate_content(
                model=model_name,
                contents=structured_user_prompt,
                config=config
            )
        else:
            # Format detection and pre-processing
            detected_format = utils.detect_office_format(raw_bytes)

            if detected_format in ["docx", "doc", "xlsx", "xls"]:
                logger.info(f"Detected Office Document layout: {detected_format.upper()}. Compiling to PDF first...")
                try:
                    raw_bytes = utils.convert_office_to_pdf_unoconv(raw_bytes, detected_format)
                    clean_b64 = base64.b64encode(raw_bytes).decode('utf-8')
                except Exception as conv_err:
                    logger.error(f"Failed Office-to-PDF pre-processing: {conv_err}")
                    return {"success": False, "error": f"Failed to pre-process {detected_format.upper()}: {str(conv_err)}"}

            if clean_b64.startswith("JVBERi"):
                detected_mime_type = "application/pdf"
            elif clean_b64.startswith("iVBOR"):
                detected_mime_type = "image/png"
            elif clean_b64.startswith("/9j/"):
                detected_mime_type = "image/jpeg"
            elif clean_b64.startswith("UklGR"):
                detected_mime_type = "image/webp"
            else:
                detected_mime_type = "application/pdf"

            document_part = types.Part.from_bytes(data=raw_bytes, mime_type=detected_mime_type)

            config = types.GenerateContentConfig(
                system_instruction=system_prompt,
                response_mime_type="application/json",
                temperature=0.0
            )

            logger.info(f"Sending request to Gemini ({model_name}) with {detected_mime_type}")

            response = client.models.generate_content(
                model=model_name,
                contents=[user_prompt, document_part],
                config=config
            )

        ai_response = response.text.strip()

        if ai_response.startswith('```json'):
            ai_response = ai_response[7:]
        if ai_response.startswith('```'):
            ai_response = ai_response[3:]
        if ai_response.endswith('```'):
            ai_response = ai_response[:-3]

        ai_response = ai_response.strip()

        extracted_data = json.loads(ai_response)
        cleaned_data = utils.clean_json_newlines(extracted_data)

        return {"success": True, "extracted_data": cleaned_data}

    except errors.APIError as api_err:
        logger.error(f"Gemini API Error [{api_err.code}]: {api_err.message}")
        return {"success": False, "error": f"API Error {api_err.code}: {api_err.message}"}
    except json.JSONDecodeError as json_err:
        logger.error(f"Gemini JSON Parse Error: {json_err}")
        return {"success": False, "error": f"Failed to parse AI output as JSON: {json_err}"}
    except Exception as e:
        logger.error(f"Gemini Processing Error: {str(e)}")
        return {"success": False, "error": str(e)}


# ---------------------------------------------------------------------------
# Dynamic Fresa Chat (Blog / Webpage Grounded Q&A)
# ---------------------------------------------------------------------------
NOT_FOUND_MARKERS = ("couldn't find that", "i can only help with", "support@fresatechnologies.com")

def _clean_html_text(raw: str, max_chars: int = 12000) -> str:
    """Strip HTML tags cleanly while preserving table cells and line breaks."""
    import html as html_lib

    cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw, flags=re.S | re.I)
    cleaned = re.sub(r"</(tr|p|div|li|h[1-6]|br)>", "\n", cleaned, flags=re.I)
    cleaned = re.sub(r"<(td|th)[^>]*>", " | ", cleaned, flags=re.I)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [re.sub(r"\s+", " ", line).strip() for line in cleaned.splitlines()]
    return "\n".join(line for line in lines if line)[:max_chars]


def _fetch_url_text(url: str, timeout: int = 12) -> str:
    """Fetch a webpage and extract clean readable text (including table rows)."""
    from urllib.request import Request, urlopen

    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")
    return _clean_html_text(raw)

def _wp_query(base: str, q: str) -> tuple[bool, list]:
    from urllib.parse import quote_plus
    from urllib.request import Request, urlopen

    url = f"{base}/wp-json/wp/v2/posts?search={quote_plus(q)}&per_page=8&_fields=link,title,content"
    try:
        req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        return (True, data) if isinstance(data, list) else (False, [])
    except Exception as exc:
        logger.warning(f"WP search failed for {q!r}: {exc}")
        return False, []

def _search_blog_articles(blog_url: str, query: str, limit: int = 3) -> list[dict[str, str]]:
    base = blog_url.rstrip("/")
    lines = [ln.strip() for ln in query.splitlines() if ln.strip()][:2] or [query]

    candidates: list[str] = []
    for line in lines:
        ws = [w for w in line.split() if len(w) > 2]
        candidates.append(line)
        if len(ws) >= 3:
            candidates += [" ".join(ws[:2]), " ".join(ws[-2:])]
        if len(ws) >= 2:
            candidates.append(max(ws, key=len))
    candidates = list(dict.fromkeys(candidates))[:8]
    q_words = {w.lower() for ln in lines for w in ln.split() if len(w) > 2}

    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(lambda q: _wp_query(base, q), candidates))

    wp_ok = any(ok for ok, _ in batches)
    seen: set[str] = set()
    scored = []
    for rank, (_, posts) in enumerate(batches):
        for p in posts:
            link = p.get("link", base)
            if link in seen:
                continue
            seen.add(link)
            title = _clean_html_text((p.get("title") or {}).get("rendered", ""), 200)
            body = _clean_html_text((p.get("content") or {}).get("rendered", ""), 8000)
            t, b = title.lower(), body.lower()
            score = 3 * sum(w in t for w in q_words) + sum(w in b for w in q_words)
            scored.append((score, -rank, {"title": title, "url": link, "content": body}))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    results = [item[2] for item in scored[:limit]]

    if not results and (not wp_ok or urlparse(base).path not in ("", "/")):
        results = [{"title": base, "url": base, "content": _fetch_url_text(base)}]

    logger.info(f"fresa search | queries={candidates} | hits={[r['title'] for r in results]}")
    return results

def _clean_history(history):
    """Drop 'not found' replies (and the question that caused them), trim long texts."""
    msgs = [
        {"role": "model" if m.get("role") == "model" else "user", "text": (m.get("text") or "").strip()}
        for m in (history or [])
    ]
    cleaned = []
    for m in msgs:
        if not m["text"]:
            continue
        if m["role"] == "model" and len(m["text"]) < 300 and any(k in m["text"].lower().replace("\u2019", "'") for k in NOT_FOUND_MARKERS):
            if cleaned and cleaned[-1]["role"] == "user":
                cleaned.pop()
            continue
        cleaned.append(m)
    while cleaned and cleaned[0]["role"] == "model":
        cleaned.pop(0)
    for m in cleaned:
        m["text"] = m["text"][: 4000 if m["role"] == "model" else 500]
    return cleaned

def _extract_search_query(
    client,
    model,
    question,
    history=None,
    image_bytes=None,
    image_mime_type=None,
    search_prompt: str | None = None,
) -> str:
    """Return up to 2 short search queries, one per line."""
    recent = ""
    if len(question.split()) <= 5:
        recent = "\n".join(f"{m['role']}: {m['text'][:200]}" for m in _clean_history(history)[-2:])

    default_rewrite_prompt = (
        "You turn a customer's message into search queries for a help-article search.\n"
        "Fix typos. Return exactly 2 lines, no numbering, no punctuation:\n"
        "Always write the keywords in English, translating if the message is in another language.\n"
        "If the message only asks to translate or change language, use the topic from the recent conversation.\n"
        "Line 1: 2-3 core noun/feature keywords (drop words like how, add, update, change, create).\n"
        "Line 2: 2-3 keywords using the wording the documentation would most likely use (synonyms).\n"
        "If the message is a pasted error or system message, use the key nouns from it.\n"
        "If a screenshot is attached, use the error text or screen name visible in it.\n"
        "If the message is a short follow-up, use the topic from the recent conversation; "
        "otherwise ignore the conversation."
    )
    prompt = (
        f"{(search_prompt or default_rewrite_prompt).strip()}\n\n"
        f"Recent conversation:\n{recent or 'None'}\n\nLatest message: {question}"
    )
    parts = [types.Part.from_text(text=prompt)]
    if image_bytes:
        parts.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime_type or "image/png"))
    try:
        resp = client.models.generate_content(
            model=model,
            contents=[types.Content(role="user", parts=parts)],
            config=types.GenerateContentConfig(temperature=0.0, max_output_tokens=256),
        )
        lines = [re.sub(r"\s+", " ", re.sub(r"[^\w\s/-]", " ", ln)).strip() for ln in (resp.text or "").splitlines()]
        return "\n".join([ln for ln in lines if ln][:2]) or question
    except Exception as exc:
        logger.warning(f"query rewrite failed: {exc}")
        return question


def ask_fresa_support(
    question: str,
    api_key: str,
    model: str,
    blog_url: str,
    system_prompt: str | None = None,
    search_prompt: str | None = None,
    history: list[dict[str, str]] | None = None,
    image_bytes: bytes | None = None,
    image_mime_type: str | None = None,
) -> dict[str, Any]:
    """Answer a question grounded to any dynamic blog_url or webpage."""
    if not api_key or not api_key.strip():
        raise RuntimeError("gemini_api_key is required.")
    if not blog_url or not blog_url.strip():
        raise RuntimeError("blog_url is required.")

    clean_q = question.strip()
    if len(clean_q) < 2 and not image_bytes:
        return {
            "answer": "Could you please share a bit more detail about your question?",
            "model": model.strip(),
            "sources": [],
        }

    client = genai.Client(api_key=api_key.strip())
    clean_hist = _clean_history(history)
    search_query = _extract_search_query(
        client,
        model.strip(),
        clean_q,
        history=clean_hist,
        image_bytes=image_bytes,
        image_mime_type=image_mime_type,
        search_prompt=search_prompt,
    )
    articles = _search_blog_articles(blog_url.strip(), search_query)
    context_blocks = "\n\n---\n\n".join(
        f"Title: {a['title']}\nURL: {a['url']}\n{a['content']}" for a in articles
    ) or "No matching documentation was found for this question."

    sources = [a["url"] for a in articles]

    default_instruction = (
        "You are a helpful support assistant. "
        f"Answer the user's question using ONLY the provided content from {blog_url}. "
        "Answer naturally and directly—do not say 'Based on the provided content'. "
        "Format step-by-step instructions clearly. "
        "If the answer is not in the provided content, say so clearly."
    )
    instruction = (system_prompt or default_instruction).strip()

    contents: list[types.Content] = []
    for msg in clean_hist[-6:]:
        role = "model" if msg.get("role") == "model" else "user"
        text = (msg.get("text") or "").strip()
        if text:
            contents.append(types.Content(role=role, parts=[types.Part.from_text(text=text)]))

    user_prompt = (
        f"User Request: {question}\n\n"
        "Retrieved Documentation (answer or give step-by-step instructions for the user's request above using these articles; "
        f"if the user only typed a feature/topic name, explain how it works or how to do it):\n{context_blocks}"
    )
    user_parts: list[types.Part] = [types.Part.from_text(text=user_prompt)]
    if image_bytes:
        user_parts.append(types.Part.from_bytes(data=image_bytes, mime_type=image_mime_type or "image/png"))

    contents.append(types.Content(role="user", parts=user_parts))

    response = client.models.generate_content(
        model=model.strip(),
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=instruction,
            temperature=0.2,
        ),
    )

    answer = response.text or "Sorry, I could not generate a response."
    return {"answer": answer, "model": model.strip(), "sources": sources}
