"""Hidden checker: python check.py <dir> -> JSON {passed, checks{...}}."""
import json, pathlib, shutil, subprocess, sys

root = pathlib.Path(sys.argv[1])
src = "\n".join(p.read_text(encoding="utf-8") for p in root.rglob("*.py"))
out = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                     cwd=root, capture_output=True, text=True)
sys.path.insert(0, str(root))
checks = {"tests_pass": out.returncode == 0, "no_old_constant": "TAX_RATE" not in src,
          "has_vat_rate": "VAT_RATE" in src}
try:
    from shop.cart import receipt  # type: ignore
    lines = receipt([("pen", 2.0, 5), ("book", 10.0, 1)], 10).splitlines()
    checks["receipt_ok"] = lines[0].startswith("pen x5") and lines[-1] == "TOTAL 21.6" and len(lines) == 3
except Exception:
    checks["receipt_ok"] = False
checks["test_for_receipt"] = "receipt" in (root / "shop/tests/test_shop.py").read_text(encoding="utf-8")
web = root / "web"
html = (web / "index.html").read_text(encoding="utf-8")
css = (web / "style.css").read_text(encoding="utf-8")
js = (web / "app.js").read_text(encoding="utf-8")
checks["ui_button"] = ('id="clear"' in html and "btn-danger" in html
                       and 'aria-label="Clear the cart"' in html)
checks["ui_css"] = (".btn-danger" in css and "#c62828" in css.lower() and ":focus" in css)
checks["ui_js_wired"] = "clearCart" in js and "getElementById(\"clear\")" in js.replace("'", '"')
node = shutil.which("node")
if node:
    probe = ("const a=require('./app.js');const s={items:[{name:'x',price:1,qty:1}]};"
             "a.clearCart(s);process.exit(s.items.length===0&&typeof a.addPen==='function'?0:1)")
    checks["ui_clear_works"] = subprocess.run([node, "-e", probe], cwd=web).returncode == 0
else:
    checks["ui_clear_works"] = "clearCart" in js and "module.exports" in js
print(json.dumps({"passed": all(checks.values()), "checks": checks}))
