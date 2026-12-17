"""Local multi-archetype HTTP server fixture for deterministic end-to-end tests."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

import pytest

# Archetype 1: Dealer.com style (dropdown nav, inline form, cookie banner, honeypot, AJAX POST)
DEALERCOM_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><head><title>Metro Toyota</title></head><body>
    <div id="onetrust-banner-sdk" role="dialog" class="cookie-banner">
      <p>We use cookies.</p>
      <button id="onetrust-accept-btn-handler">Accept All</button>
    </div>
    <header>
      <nav>
        <ul style="list-style:none;display:flex;gap:20px;">
          <li><a href="#">Inventory</a>
            <ul class="dropdown" style="display:none;">
              <li><a href="/new-inventory/index.htm">New Inventory</a></li>
              <li><a href="/used-inventory/index.htm">Used Inventory</a></li>
            </ul>
          </li>
          <li><a href="/service/">Service</a></li>
          <li><a href="/finance/">Finance</a></li>
        </ul>
      </nav>
    </header>
    <main><h1>Welcome to Metro Toyota</h1></main>
    <script>
      document.querySelector('nav li').addEventListener('mouseenter', () => {
        document.querySelector('.dropdown').style.display = 'block';
      });
      document.getElementById('onetrust-accept-btn-handler').onclick = () => {
        document.getElementById('onetrust-banner-sdk').remove();
      };
    </script>
    </body></html>""",
    "/new-inventory/index.htm": """<!doctype html><html><head><title>New Inventory | Metro Toyota</title></head><body>
    <header><nav><a href="/new-inventory/index.htm">New Inventory</a></nav></header>
    <h1>New Vehicle Inventory</h1>
    <div class="vehicle-card" data-vin="4T1B11HK5JU123456">
      <h2>2026 Toyota Camry SE</h2>
      <p>Price: $31,450 | Stock #T26001 | VIN: 4T1B11HK5JU123456</p>
      <a href="/new/Toyota/2026-Toyota-Camry-4T1B11HK5JU123456.htm">View Details</a>
      <a href="#" class="btn">Get ePrice</a>
    </div>
    <div class="vehicle-card" data-vin="4T1B11HK5JU654321">
      <h2>2026 Toyota RAV4 XLE</h2>
      <p>Price: $34,900 | Stock #T26002 | VIN: 4T1B11HK5JU654321</p>
      <a href="/new/Toyota/2026-Toyota-RAV4-4T1B11HK5JU654321.htm">View Details</a>
    </div>
    </body></html>""",
    "/new/Toyota/2026-Toyota-Camry-4T1B11HK5JU123456.htm": """<!doctype html><html><head><title>2026 Toyota Camry SE | Metro Toyota</title></head><body>
    <h1>2026 Toyota Camry SE</h1>
    <p>VIN: 4T1B11HK5JU123456 | Stock #T26001 | Exterior: Midnight Black | MSRP: $31,450</p>
    <section>
      <h2>Check Availability</h2>
      <form id="leadForm">
        <label for="fn">First Name</label><input id="fn" name="firstName" required />
        <label for="ln">Last Name</label><input id="ln" name="lastName" required />
        <label for="em">Email</label><input id="em" name="email" type="email" required />
        <label for="ph">Phone</label><input id="ph" name="phone" type="tel" required />
        <label for="cm">Comments</label><textarea id="cm" name="comments"></textarea>
        <!-- Honeypot field -->
        <input type="text" name="website_hp" style="display:none;" tabindex="-1" aria-hidden="true" />
        <button type="submit">Check Availability</button>
      </form>
      <div id="msg"></div>
    </section>
    <footer>
      <form id="newsletter">
        <input type="email" placeholder="Newsletter Email" />
        <button type="submit">Subscribe</button>
      </form>
    </footer>
    <script>
      document.getElementById('leadForm').addEventListener('submit', async (e) => {
        e.preventDefault();
        const hp = document.querySelector('[name="website_hp"]').value;
        if (hp) { document.getElementById('msg').innerText = 'Spam detected'; return; }
        const resp = await fetch('/api/lead', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ok: true}) });
        const data = await resp.json();
        document.getElementById('leadForm').style.display = 'none';
        document.getElementById('msg').innerText = 'Thank you, ' + document.getElementById('fn').value + ' ' + document.getElementById('ln').value + '! Someone from our team will contact you shortly.';
      });
    </script>
    </body></html>""",
}

# Archetype 2: DealerOn style (CTA button opens modal with required checkbox, redirects to thank-you)
DEALERON_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><head><title>Lakeside Honda</title></head><body>
    <header><nav>
      <a href="/searchused.aspx">Used Vehicles</a>
      <a href="/searchnew.aspx">New Vehicles</a>
      <a href="/specials.htm">New Specials</a>
    </nav></header>
    <main><h1>Lakeside Honda</h1></main>
    </body></html>""",
    "/searchnew.aspx": """<!doctype html><html><head><title>New Vehicles | Lakeside Honda</title></head><body>
    <h1>New Inventory</h1>
    <div id="results">Loading...</div>
    <script>
      setTimeout(() => {
        document.getElementById('results').innerHTML = `
          <article class="vehicle-item">
            <h3>2026 Honda Civic Sport</h3>
            <div>$27,800 | VIN: 2HGFE2F59TH111222</div>
            <a href="/vehicle-details/new-2026-honda-civic-2HGFE2F59TH111222">See Details</a>
          </article>
          <article class="vehicle-item">
            <h3>2026 Honda CR-V EX</h3>
            <div>$35,200 | VIN: 2HKRS4H59TH333444</div>
            <a href="/vehicle-details/new-2026-honda-crv-2HKRS4H59TH333444">See Details</a>
          </article>
        `;
      }, 250);
    </script>
    </body></html>""",
    "/vehicle-details/new-2026-honda-civic-2HGFE2F59TH111222": """<!doctype html><html><head><title>2026 Honda Civic Sport</title></head><body>
    <h1>2026 Honda Civic Sport</h1>
    <p>VIN: 2HGFE2F59TH111222 | Stock: H9012 | Transmission: CVT | Drivetrain: FWD</p>
    <button id="openModalBtn" type="button">Confirm Availability</button>
    <div id="modal" role="dialog" aria-modal="true" style="display:none;">
      <h2 class="modal-title">Confirm Vehicle Availability</h2>
      <form id="modalForm" action="/thank-you.aspx" method="post">
        <input name="first_name" placeholder="First Name" required />
        <input name="last_name" placeholder="Last Name" required />
        <input name="email" type="email" placeholder="Email Address" required />
        <input name="phone" type="tel" placeholder="Phone Number" required />
        <input name="zip" placeholder="ZIP Code" />
        <label><input type="checkbox" id="agree" /> I agree to the privacy policy (required)</label>
        <div id="err" style="color:red;"></div>
        <button type="submit">Submit Request</button>
      </form>
    </div>
    <script>
      document.getElementById('openModalBtn').onclick = () => {
        document.getElementById('modal').style.display = 'block';
      };
      document.getElementById('modalForm').onsubmit = (e) => {
        if (!document.getElementById('agree').checked) {
          e.preventDefault();
          document.getElementById('err').innerText = 'This field is required';
          return false;
        }
      };
    </script>
    </body></html>""",
    "/thank-you.aspx": """<!doctype html><html><head><title>Thank You</title></head><body>
    <h1>Thank You for Your Inquiry!</h1>
    <p>We have received your request and a representative will reach out soon.</p>
    </body></html>""",
}

# Archetype 3: Model showcase -> SRP -> VDP with iframe form (full name + select)
IFRAME_ARCHETYPE_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><head><title>Summit Ford</title></head><body>
    <header><nav><a href="/new-models/">Shop New</a></nav></header>
    </body></html>""",
    "/new-models/": """<!doctype html><html><head><title>New Ford Models</title></head><body>
    <h1>New Ford Lineup 2026</h1>
    <div class="model-card">
      <h3>2026 Ford F-150</h3>
      <p>$45,000 Starting MSRP</p>
      <a href="/inventory/new/?model=F-150">View All 12 Available</a>
    </div>
    <div class="model-card">
      <h3>2026 Ford Bronco</h3>
      <p>$42,000 Starting MSRP</p>
      <a href="/inventory/new/?model=Bronco">View All 5 Available</a>
    </div>
    </body></html>""",
    "/inventory/new/?model=F-150": """<!doctype html><html><head><title>New F-150 Inventory</title></head><body>
    <h1>New 2026 Ford F-150 Inventory</h1>
    <div class="listing">
      <h2>2026 Ford F-150 XLT</h2>
      <p>$51,200 | VIN: 1FTEW1EP5TFA11111</p>
      <a href="/vdp/new-2026-ford-f150-1FTEW1EP5TFA11111">View Details</a>
    </div>
    <div class="listing">
      <h2>2026 Ford F-150 Lariat</h2>
      <p>$62,400 | VIN: 1FTEW1EP5TFA22222</p>
      <a href="/vdp/new-2026-ford-f150-1FTEW1EP5TFA22222">View Details</a>
    </div>
    </body></html>""",
    "/vdp/new-2026-ford-f150-1FTEW1EP5TFA11111": """<!doctype html><html><head><title>2026 Ford F-150 XLT</title></head><body>
    <h1>2026 Ford F-150 XLT</h1>
    <p>VIN: 1FTEW1EP5TFA11111 | Engine: 2.7L EcoBoost | Mileage: 5</p>
    <iframe src="/lead-iframe" width="450" height="400"></iframe>
    </body></html>""",
    "/lead-iframe": """<!doctype html><html><body>
    <h3>Get Today's Price</h3>
    <form id="ifrm">
      <label for="fullname">Full Name</label><input id="fullname" name="fullName" required />
      <label for="email">Email</label><input id="email" name="email" type="email" required />
      <label for="phone">Phone</label><input id="phone" name="phone" type="tel" required />
      <label for="pref">Preferred Contact</label>
      <select id="pref" name="contactMethod" required>
        <option value="">Select One</option>
        <option value="email">Email</option>
        <option value="phone">Phone</option>
      </select>
      <button type="submit">Unlock Price</button>
    </form>
    <div id="done"></div>
    <script>
      document.getElementById('ifrm').onsubmit = (e) => {
        e.preventDefault();
        document.getElementById('ifrm').style.display = 'none';
        document.getElementById('done').innerText = 'Your request has been submitted!';
      };
    </script>
    </body></html>""",
}

# Archetype 4: CAPTCHA blocked VDP (should NOT report confirmed)
CAPTCHA_BLOCKED_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><body><header><nav><a href="/new-inventory/">New Inventory</a></nav></header></body></html>""",
    "/new-inventory/": """<!doctype html><html><body>
    <div class="card"><h3>2026 Kia Telluride</h3><p>$41,000 | VIN: 5XYP34GC5TG123999</p><a href="/new/2026-kia-telluride-5XYP34GC5TG123999">View Details</a></div>
    <div class="card"><h3>2026 Kia Sorento</h3><p>$36,000 | VIN: 5XYP34GC5TG123888</p><a href="/new/2026-kia-sorento-5XYP34GC5TG123888">View Details</a></div>
    </body></html>""",
    "/new/2026-kia-telluride-5XYP34GC5TG123999": """<!doctype html><html><body>
    <h1>2026 Kia Telluride</h1>
    <p>VIN: 5XYP34GC5TG123999 | Exterior: White</p>
    <form id="capForm">
      <input name="firstName" placeholder="First Name" required />
      <input name="lastName" placeholder="Last Name" required />
      <input name="email" type="email" placeholder="Email" required />
      <div class="cf-turnstile" style="width:300px;height:65px;border:1px solid #ccc;">Turnstile Widget</div>
      <button type="submit">Submit</button>
    </form>
    </body></html>""",
}

# Archetype 5: SPA React div-form without <form> tag + sticky header + non-email marketing opt-in
SPA_DIV_FORM_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><head><title>Apex Mazda</title></head><body>
    <header><nav><a href="/new-vehicles/">New Inventory</a></nav></header>
    </body></html>""",
    "/new-vehicles/": """<!doctype html><html><body>
    <h1>New Mazda Inventory</h1>
    <div class="vehicle-card">
      <h2>2026 Mazda CX-50 Turbo</h2>
      <p>$38,900 | VIN: 7MMVABDM5TN123456</p>
      <a href="/inventory/new-2026-mazda-cx50-7MMVABDM5TN123456">View Details</a>
    </div>
    <div class="vehicle-card">
      <h2>2026 Mazda3 Hatchback</h2>
      <p>$29,500 | VIN: 3MZBPBDM5TM654321</p>
      <a href="/inventory/new-2026-mazda3-3MZBPBDM5TM654321">View Details</a>
    </div>
    </body></html>""",
    "/inventory/new-2026-mazda-cx50-7MMVABDM5TN123456": """<!doctype html><html><body>
    <h1>2026 Mazda CX-50 Turbo</h1>
    <p>VIN: 7MMVABDM5TN123456 | Exterior: Soul Red | MSRP: $38,900</p>
    <!-- Background widget with an input that could trap stale data-dl-field tags -->
    <form id="bgWidget"><input id="bgName" placeholder="First Name" /><input id="bgOther" placeholder="Address" /></form>
    <button id="epriceBtn" type="button">Get Today's Price</button>
    <div id="spaModal" role="dialog" aria-modal="true" style="display:none;position:fixed;top:40px;left:40px;background:#fff;padding:20px;">
      <h2>Get Today's Best Price</h2>
      <input id="fn" placeholder="First Name" />
      <input id="ln" placeholder="Last Name" />
      <input id="em" type="email" placeholder="Email Address" />
      <input id="ph" type="tel" placeholder="Phone Number" />
      <input id="zp" type="tel" name="zip" placeholder="Zip Code" />
      <button id="sendBtn" type="button">Unlock Price</button>
      <div id="status"></div>
    </div>
    <script>
      document.getElementById('epriceBtn').onclick = () => {
        document.getElementById('spaModal').style.display = 'block';
      };
      document.getElementById('sendBtn').onclick = async () => {
        const fn = document.getElementById('fn').value;
        const zp = document.getElementById('zp').value;
        if (!fn || zp !== '60601') {
          document.getElementById('status').innerText = 'First Name is required';
          return;
        }
        await fetch('/api/lead', { method: 'POST', body: '{}' });
        document.getElementById('spaModal').innerHTML = '<p>Thank you! Your e-price quote is on its way.</p>';
      };
    </script>
    </body></html>""",
}

# Archetype 6: DealerInspire external submit button outside <form> + confirmation URL with server error rejection
EXTERNAL_SUBMIT_ERROR_PAGES: dict[str, str] = {
    "/": """<!doctype html><html><head><title>Crestline BMW</title></head><body>
    <header><nav><a href="/new-vehicles/">New Vehicles</a></nav></header>
    </body></html>""",
    "/new-vehicles/": """<!doctype html><html><body>
    <h1>New Inventory</h1>
    <div class="card"><h2>2026 BMW X3</h2><p>$52,000 | VIN: 5UX53DP05T9123456</p><a href="/inventory/new-2026-bmw-x3-5UX53DP05T9123456/">View Details</a></div>
    <div class="card"><h2>2026 BMW X5</h2><p>$68,000 | VIN: 5UXCR6C05T9654321</p><a href="/inventory/new-2026-bmw-x5-5UXCR6C05T9654321/">View Details</a></div>
    </body></html>""",
    "/inventory/new-2026-bmw-x3-5UX53DP05T9123456/": """<!doctype html><html><body>
    <h1>2026 BMW X3</h1>
    <p>VIN: 5UX53DP05T9123456 | Exterior: Alpine White</p>
    <p>Review: Best salesman ever! Thank you John!</p>
    <a class="di-modal" href="#">Check Availability</a>
    <div id="di-modal" style="display:none;position:fixed;inset:0;background:#fff;">
      <div id="modal__main-form" class="di-modal-content replaced-submit-btn">
        <h2>Check Availability</h2>
        <div class="gform_wrapper">
          <form id="gform_10" action="/contact-form-confirm.htm" method="post">
            <label for="f1">First Name*</label><input id="f1" name="input_1" required />
            <label for="f2">Last Name*</label><input id="f2" name="input_2" required />
            <label for="f3">Email*</label><input id="f3" name="input_3" type="email" required />
            <input type="submit" style="display:none;" value="Check Availability" />
          </form>
        </div>
        <button id="extSubmit" type="button" class="button--primary gform_button">Check Availability</button>
      </div>
    </div>
    <script>
      document.querySelector('a.di-modal').onclick = (e) => {
        e.preventDefault();
        document.getElementById('di-modal').style.display = 'block';
      };
      document.getElementById('extSubmit').onclick = () => {
        document.getElementById('gform_10').submit();
      };
    </script>
    </body></html>""",
    "/contact-form-confirm.htm": """<!doctype html><html><body>
    <h1>Price Coming Shortly</h1>
    <div class="alert-danger">Sorry! Unfortunately, we were unable to process your request at this time. Please try again later.</div>
    </body></html>""",
}


def _make_handler(pages: dict[str, str]) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            html = pages.get(self.path)
            if html is None:
                self.send_response(404)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(b"<h1>404 Page Not Found</h1>")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode("utf-8"))

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            _ = self.rfile.read(length) if length > 0 else b""
            if self.path in ("/thank-you.aspx", "/contact-form-confirm.htm"):
                html = pages[self.path]
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(html.encode("utf-8"))
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "leadId": "TEST-123"}).encode("utf-8"))

        def log_message(self, format: str, *args: Any) -> None:
            return

    return Handler


@pytest.fixture
def serve_site() -> Callable[[dict[str, str]], str]:
    servers: list[ThreadingHTTPServer] = []

    def _start(pages: dict[str, str]) -> str:
        srv = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(pages))
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        servers.append(srv)
        host, port = srv.server_address
        return f"http://{host}:{port}"

    yield _start

    for srv in servers:
        srv.shutdown()
        srv.server_close()
