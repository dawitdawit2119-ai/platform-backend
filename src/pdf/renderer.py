from jinja2 import Environment, FileSystemLoader
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

env = Environment(
    loader=FileSystemLoader(str(BASE_DIR / "templates"))
)


def render_pdf(template_name: str, context: dict) -> bytes:
    # Lazy import to avoid startup errors if GTK+ libraries aren't available
    try:
        from weasyprint import HTML, CSS
    except (ImportError, OSError) as e:
        raise RuntimeError(
            "WeasyPrint is not available. Please install GTK+ runtime libraries. "
            "On Windows, download from: https://github.com/tschoonj/GTK-for-Windows-Runtime-Environment-Installer/releases"
        ) from e
    
    logo_path = (BASE_DIR / "assets/logo.png").as_uri()
    stamp_path = (BASE_DIR / "assets/stamp.png").as_uri()
    # Decide stylesheet based on content type
    content_type = context.get("content", {}).get("type")

    if content_type == "INVOICE":
        styles_path = (BASE_DIR / "assets/invoicestyle.css").as_uri()
    else:
        styles_path = (BASE_DIR / "assets/styles.css").as_uri()
    html_str = env.get_template(template_name).render(
        **context,
        logo_path=logo_path,
        stamp_path=stamp_path,
        styles_path=styles_path,
    )

    return HTML(
        string=html_str,
        base_url=BASE_DIR.as_uri()
    ).write_pdf(
        stylesheets=[CSS(styles_path)]
    )
