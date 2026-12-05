"""Export test scripts: Selenium (Python), workname1 TOML, PostScope JSON.

The Selenium script uses plain WebDriver defaults. WebDriver marks the browser as automated
(navigator.webdriver = true, as required by the W3C spec); the export leaves that as it is.
"""
from __future__ import annotations

import json

DISCLAIMER = "Only for testing your own or permitted sites. Get the site operator's permission first."


def _py(v: object) -> str:
    return json.dumps(v, ensure_ascii=False)


def _toml_str(v: str) -> str:
    return json.dumps(v, ensure_ascii=False)  # TOML basic strings use the same escapes as JSON


def _comment(v: object) -> str:
    """Text for a single-line comment: a line break in a (possibly imported) test name or selector
    must not end the comment and turn the rest into code."""
    return " ".join(str(v).split())


def _selenium_key(key: str) -> str:
    special = {"Enter": "ENTER", "Tab": "TAB", "Escape": "ESCAPE", "Backspace": "BACKSPACE", "Delete": "DELETE",
               "ArrowUp": "ARROW_UP", "ArrowDown": "ARROW_DOWN", "ArrowLeft": "ARROW_LEFT", "ArrowRight": "ARROW_RIGHT",
               "PageUp": "PAGE_UP", "PageDown": "PAGE_DOWN", "Home": "HOME", "End": "END", "Space": "SPACE"}
    return f"Keys.{special[key]}" if key in special else _py(key)


def to_selenium(script: dict, cfg: dict, proxy_port: int, spki: str | None) -> str:
    lines = [
        f"# PostScope test \"{_comment(script['name'])}\" as a Selenium script (Python).",
        f"# {DISCLAIMER}",
        "# Requires: pip install selenium   (Selenium Manager downloads the matching chromedriver)",
        "import time",
        "",
        "from selenium import webdriver",
        "from selenium.webdriver.common.action_chains import ActionChains",
        "from selenium.webdriver.common.by import By",
        "from selenium.webdriver.common.keys import Keys",
        "from selenium.webdriver.support import expected_conditions as EC",
        "from selenium.webdriver.support.ui import Select, WebDriverWait",
        "",
        f"REPEAT = {int(cfg.get('repeat', 1))}",
        f"PAUSE_BETWEEN_RUNS = {float(cfg.get('pause_ms', 1000)) / 1000}  # s",
        f"STEP_DELAY = {float(cfg.get('step_delay_ms', 300)) / 1000}  # s",
        f"TIMEOUT = {float(cfg.get('timeout_ms', 10000)) / 1000}  # s",
        "# Capture via PostScope: set to True, PostScope must be running",
        "USE_POSTSCOPE_PROXY = False",
        f"PROXY = \"127.0.0.1:{proxy_port}\"",
        f"POSTSCOPE_CA_SPKI = {_py(spki or '')}  # accepts only PostScope's certificate",
        "",
        "",
        "def find(driver, selectors, visible=True):",
        "    \"\"\"First matching selector wins (CSS, or XPath when it starts with / or ().\"\"\"",
        "    cond = EC.visibility_of_element_located if visible else EC.presence_of_element_located",
        "    end = time.time() + TIMEOUT",
        "    while True:",
        "        for sel in selectors:",
        "            by = By.XPATH if sel.startswith((\"/\", \"(\")) else By.CSS_SELECTOR",
        "            try:",
        "                return WebDriverWait(driver, 0.3).until(cond((by, sel)))",
        "            except Exception:",
        "                pass",
        "        if time.time() > end:",
        "            raise TimeoutError(f\"Element not found: {selectors[0]}\")",
        "",
        "",
        "def run(driver):",
    ]
    body: list[str] = []
    for st in script["steps"]:
        a = st.get("action")
        sels = _py(st.get("selectors") or [])
        if a == "goto":
            body.append(f"driver.get({_py(st.get('url', ''))})")
        elif a == "wait":
            body.append(f"time.sleep({float(st.get('ms', 0)) / 1000})")
        elif a == "click":
            for _ in range(max(1, int(st.get("count", 1)))):
                body.append(f"find(driver, {sels}).click()")
        elif a == "type":
            body += [f"el = find(driver, {sels})", "el.clear()", f"el.send_keys({_py(st.get('text', ''))})"]
        elif a == "clear":
            body.append(f"find(driver, {sels}).clear()")
        elif a == "select":
            body.append(f"Select(find(driver, {sels})).select_by_value({_py(st.get('value', ''))})")
        elif a == "press":
            mods = {"ctrl": "Keys.CONTROL", "alt": "Keys.ALT", "shift": "Keys.SHIFT", "meta": "Keys.META"}
            chain = "ActionChains(driver)"
            for m in st.get("mods") or []:
                chain += f".key_down({mods[m]})"
            chain += f".send_keys({_selenium_key(st.get('key', ''))})"
            for m in reversed(st.get("mods") or []):
                chain += f".key_up({mods[m]})"
            body.append(chain + ".perform()")
        elif a == "hover":
            body.append(f"ActionChains(driver).move_to_element(find(driver, {sels})).perform()")
        elif a == "scroll":
            body.append(f"driver.execute_script(\"window.scrollTo(0, {int(st.get('y', 0))})\")")
        elif a == "scroll_to":
            body.append(f"driver.execute_script(\"arguments[0].scrollIntoView({{block: 'center'}})\", find(driver, {sels}, visible=False))")
        elif a == "read":
            body.append(f"print(\"read:\", find(driver, {sels}, visible=False).text)")
        elif a == "read_attr":
            body.append(f"print(\"read_attr:\", find(driver, {sels}, visible=False).get_attribute({_py(st.get('attr', ''))}))")
        elif a == "assert":
            if st.get("text"):
                body.append(f"assert {_py(st['text'])} in find(driver, {sels}, visible=False).text")
            else:
                body.append(f"find(driver, {sels}, visible=False)")
        elif a == "eval":
            body.append(f"print(\"eval:\", driver.execute_script(\"return \" + {_py(st.get('script', ''))}))")
        body.append("time.sleep(STEP_DELAY)")
    lines += ["    " + b for b in body] or ["    pass"]
    lines += [
        "",
        "",
        "def main():",
        "    options = webdriver.ChromeOptions()",
        "    if USE_POSTSCOPE_PROXY:",
        "        options.add_argument(f\"--proxy-server=http://{PROXY}\")",
        "        options.add_argument(\"--proxy-bypass-list=<-loopback>\")",
        "        if POSTSCOPE_CA_SPKI:",
        "            options.add_argument(f\"--ignore-certificate-errors-spki-list={POSTSCOPE_CA_SPKI}\")",
        "    driver = webdriver.Chrome(options=options)",
        "    try:",
        "        for i in range(REPEAT):",
        "            if i:",
        "                time.sleep(PAUSE_BETWEEN_RUNS)",
        "            print(f\"Run {i + 1}/{REPEAT}\")",
        "            run(driver)",
        "    finally:",
        "        driver.quit()",
        "",
        "",
        "if __name__ == \"__main__\":",
        "    main()",
        "",
    ]
    return "\n".join(lines)


def to_toml(script: dict, cfg: dict) -> str:
    """workname1 format. Only the first selector is used (no fallbacks there)."""
    steps = list(script["steps"])
    start = steps[0]["url"] if steps and steps[0].get("action") == "goto" else "about:blank"
    if steps and steps[0].get("action") == "goto":
        steps = steps[1:]
    out = [
        f"# PostScope test \"{_comment(script['name'])}\" in workname1 format.",
        f"# {DISCLAIMER}",
        f"url = {_toml_str(start)}",
        f"delay_ms = {int(cfg.get('step_delay_ms', 300))}",
        f"query_timeout_ms = {int(cfg.get('timeout_ms', 10000))}",
        "",
    ]

    def action(**kv: object) -> None:
        out.append("[[actions]]")
        for k, v in kv.items():
            if isinstance(v, list):
                out.append(f"{k} = [{', '.join(_toml_str(str(x)) for x in v)}]")
            elif isinstance(v, (int, float)) and not isinstance(v, bool):
                out.append(f"{k} = {v}")
            else:
                out.append(f"{k} = {_toml_str(str(v))}")
        out.append("")

    for st in steps:
        a = st.get("action")
        sel = (st.get("selectors") or [""])[0]
        if a == "goto":
            action(type="goto", url=st.get("url", ""))
        elif a == "wait":
            action(type="wait", ms=int(st.get("ms", 0)))
        elif a == "click":
            action(type="click", selector=sel, count=int(st.get("count", 1)))
        elif a == "type":
            action(type="clear", selector=sel)  # workname1 "type" appends
            action(type="type", selector=sel, text=st.get("text", ""))
        elif a in ("clear", "hover", "scroll_to", "read"):
            action(type=a, selector=sel)
        elif a == "read_attr":
            action(type="read_attr", selector=sel, attr=st.get("attr", ""))
        elif a == "press":
            kv: dict = {"type": "press", "key": st.get("key", "").lower()}
            if st.get("mods"):
                kv["mods"] = st["mods"]
            action(**kv)
        elif a == "scroll":
            action(type="eval", script=f"window.scrollTo(0, {int(st.get('y', 0))})")
        elif a == "select":
            js = ("(() => { const el = %s; el.value = %s; el.dispatchEvent(new Event('change', {bubbles: true})); "
                  "return el.value })()") % (
                f"document.evaluate({_py(sel)}, document, null, 9, null).singleNodeValue" if sel.startswith(("/", "("))
                else f"document.querySelector({_py(sel)})", _py(st.get("value", "")))
            action(type="eval", script=js)
        elif a == "eval":
            action(type="eval", script=st.get("script", ""))
        elif a == "assert":
            out.append(f"# assert {_comment(sel)} {_comment(repr(st.get('text', '')))} (not available in workname1)")
            out.append("")
    return "\n".join(out)


def to_json(script: dict, cfg: dict) -> str:
    return json.dumps({"postscope_test": 1, "name": script["name"], "settings": cfg, "steps": script["steps"]},
                      ensure_ascii=False, indent=2)
