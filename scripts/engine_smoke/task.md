You work in the Python project in the current directory (package `shop`, tests in `shop/tests`).
Do all of this using your tools, then stop:

1. Run the tests (`python -m pytest -q`) and find out why they fail. Fix the real bugs in the code, not the tests.
2. Rename the constant `TAX_RATE` to `VAT_RATE` everywhere it is used (search the whole project; no `TAX_RATE` may remain, including the tests if they mention it).
3. Add a function `receipt(items, discount_percent=0)` to `shop/cart.py` that returns ONE string (lines joined with a newline character, not a list) with one line per item as `"<name> x<qty> = <line total>"` followed by a last line `"TOTAL <total>"` (use the existing `total`). Add a test for it in `shop/tests/test_shop.py`.
4. UI part (folder `web/`, plain HTML/CSS/JS, no libraries): add a "Clear cart" button to `index.html` with id `clear`, class `btn btn-danger` and an `aria-label="Clear the cart"`. Style `.btn-danger` in `style.css` with a red background (#c62828) and white text, and a visible focus outline. In `app.js` add and export (`module.exports`) a function `clearCart(target)` that empties `target.items`; the button click must call it and re-render. If you can open the page in a browser or run it in node, check it; say which you did.
5. Run the tests again; they must all pass. Do not install anything and do not touch files outside this directory.
Finish with one sentence: what the bugs were, and one sentence on how you checked the UI part.
