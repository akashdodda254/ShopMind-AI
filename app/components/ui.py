"""Page setup shared by every Streamlit page: config, CSS, plotly template, image-fallback script."""

import sys
from functools import lru_cache
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:  # lets pages import `src` and `app` when run by Streamlit
    sys.path.insert(0, str(ROOT))

from app.components import theme  # noqa: E402

CSS_FILE = ROOT / "app" / "assets" / "style.css"
FAVICON = ROOT / "app" / "assets" / "favicon.png"
LOGO_SVG = ROOT / "app" / "assets" / "logo.svg"

_IMG_FALLBACK = """
<script>
const d = window.parent.document;
if (!d.__smImg) {
  d.__smImg = true;
  const svg = "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><rect width='100' height='100' fill='#fff'/>" +
    "<g fill='none' stroke='#C5CAD6' stroke-width='3'><rect x='24' y='30' width='52' height='40' rx='5'/>" +
    "<circle cx='40' cy='44' r='5'/><path d='M26 66l16-14 12 10 8-6 12 10'/></g></svg>";
  const PH = "data:image/svg+xml;utf8," + encodeURIComponent(svg);
  const SEL = ".pimg img, .gallery-main img, .thumb img";
  const fix = (img) => {
    if (img.dataset.sm) return; img.dataset.sm = "1";
    img.addEventListener("error", () => { if (img.src !== PH) img.src = PH; });
    if (img.complete && img.naturalWidth === 0 && img.getAttribute("src")) img.src = PH;
  };
  const scan = () => d.querySelectorAll(SEL).forEach(fix);
  new MutationObserver(scan).observe(d.body, {childList: true, subtree: true});
  scan();
}
</script>
"""


@lru_cache(maxsize=1)
def _css() -> str:
    """Stylesheet text (read once)."""
    return CSS_FILE.read_text(encoding="utf-8")


def setup(title: str, icon: str = "🛍️") -> None:
    """Call first on every page: page config, global CSS, chart template, sidebar brand."""
    st.set_page_config(page_title=f"{title} · ShopMind AI", page_icon=str(FAVICON), layout="wide", initial_sidebar_state="expanded")
    st.markdown(f"<style>{_css()}</style>", unsafe_allow_html=True)
    theme.register_template()
    st.iframe(_IMG_FALLBACK, width=1, height=1)  # runs the image-fallback script in the parent page
    logo = LOGO_SVG.read_text(encoding="utf-8").replace('width="128" height="128"', 'width="38" height="38"', 1).replace('id="g"', 'id="g-side"').replace("url(#g)", "url(#g-side)")
    st.sidebar.markdown(
        f"<div style='display:flex;align-items:center;gap:.65rem;margin-bottom:.8rem'>{logo.replace(chr(10), '')}"
        "<div><div style='font-weight:800;font-size:1.15rem;letter-spacing:-0.02em;line-height:1.1'>ShopMind <span style='color:#7C5CFF'>AI</span></div>"
        "<div style='color:#8A94A8;font-size:.74rem'>E-commerce intelligence</div></div></div>",
        unsafe_allow_html=True,
    )


def require_data() -> None:
    """Stop the page with instructions if the pipeline has not produced the tables yet."""
    from src import config

    if not config.PRODUCTS_PQ.exists():
        st.error("No data yet. In a terminal run: `python run_pipeline.py`, then refresh this page.")
        st.stop()


def plot(fig, key: str | None = None) -> None:
    """Render a plotly figure with the shared template and no toolbar clutter."""
    st.plotly_chart(fig, width="stretch", config={"displayModeBar": False}, key=key)
