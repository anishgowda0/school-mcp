"""auto_signin against a fake Microsoft sign-in page (same element ids), in a real browser."""
import pytest

from school_mcp import signin

pw = pytest.importorskip("playwright.async_api")

PAGE = """<!doctype html><title>login</title><div id=app></div><script>
const app = document.getElementById('app'); let step = 'user';
const sp = new URLSearchParams(location.search); const wantOtp = sp.get('otp') !== '0';
function show() {
  if (step == 'user') app.innerHTML = '<input name=loginfmt><span id=usernameError style=display:none>';
  if (step == 'pass') app.innerHTML = '<input type=password name=passwd>';
  if (step == 'number') app.innerHTML = '<div id=idRichContext_DisplaySign>47</div>' +
      (wantOtp ? '<a id=signInAnotherWay href=#>other way</a>' : '');
  if (step == 'list') app.innerHTML = '<div data-value=PhoneAppNotification>push</div><div data-value=PhoneAppOTP>code</div>';
  if (step == 'otp') app.innerHTML = '<input id=idTxtBx_SAOTCC_OTC>';
  if (step == 'kmsi') app.innerHTML = '<input type=checkbox id=KmsiCheckboxField><button id=idSIButton9>Yes</button>';
  const f = app.querySelector('input:not([type=checkbox])');
  if (f) f.addEventListener('keydown', e => { if (e.key != 'Enter') return;
    if (step == 'user') step = 'pass';
    else if (step == 'pass') step = 'number';
    else if (step == 'otp') { if (f.value != '123456') { step = 'bad'; app.innerHTML = '<span id=idSpan_SAOTCC_Error_OTC>bad</span>'; return; } step = 'kmsi'; }
    show(); });
  const a = document.getElementById('signInAnotherWay'); if (a) a.onclick = () => { step = 'list'; show(); };
  const po = app.querySelector('[data-value=PhoneAppOTP]'); if (po) po.onclick = () => { step = 'otp'; show(); };
  const pn = app.querySelector('[data-value=PhoneAppNotification]'); if (pn) pn.onclick = () => { step = 'number'; show(); };
  const y = document.getElementById('idSIButton9'); if (y) y.onclick = () => { location.href = 'https://app.test/d2l/home'; };
}
show();
</script>"""


class UI:
    def __init__(self, code="123456"):
        self.numbers, self.codes, self._code = [], 0, code

    def number(self, n):
        self.numbers.append(n)

    async def code(self):
        self.codes += 1
        return self._code


async def _run(url, ui, creds=("a@purdue.edu", "pw"), timeout_ms=20_000):
    async with pw.async_playwright() as p:
        try:
            b = await p.chromium.launch()
        except Exception:
            pytest.skip("no Chromium installed")
        page = await b.new_page()
        await page.route("https://login.test/**", lambda r: r.fulfill(body=PAGE, content_type="text/html"))
        await page.route("https://app.test/**", lambda r: r.fulfill(body="home", content_type="text/html"))
        await page.goto(url)
        ok = lambda u: u.startswith("https://app.test/d2l/")
        try:
            return await signin.auto_signin(page, creds, ok, ui, timeout_ms)
        finally:
            await b.close()


async def test_uses_the_code_option():
    ui = UI()
    assert await _run("https://login.test/", ui) is True
    assert ui.codes == 1 and ui.numbers == []


async def test_falls_back_to_the_number_when_no_code_option():
    ui = UI()
    # no "sign in another way" link: the number is announced and we wait (then time out)
    assert await _run("https://login.test/?otp=0", ui, timeout_ms=6_000) is False
    assert ui.numbers == ["47"] and ui.codes == 0


async def test_wrong_code_fails():
    assert await _run("https://login.test/", UI(code="000000")) is False
