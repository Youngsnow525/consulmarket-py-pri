from pathlib import Path
from playwright.sync_api import sync_playwright

RUTA_PERFIL_POR_DEFECTO = Path("./perfil_sesion_playwright")


def es_pantalla_login(url: str) -> bool:
    url_baja = (url or "").lower()
    return any(clave in url_baja for clave in ("login", "signin", "auth", "iniciar-sesion", "account"))


def abrir_perfil_para_sesion(
    url: str,
    carpeta_perfil: Path = RUTA_PERFIL_POR_DEFECTO,
    esperar_segundos: int = 25,
) -> dict:
    """
    Abre la URL con un perfil persistente en modo visible para que puedas
    iniciar sesión o verificar el estado antes de correr consultas en lote.
    """
    carpeta_perfil = Path(carpeta_perfil)
    carpeta_perfil.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        context = p.chromium.launch_persistent_context(
            user_data_dir=str(carpeta_perfil),
            headless=False,
            args=["--disable-blink-features=AutomationControlled"],
            viewport={"width": 1366, "height": 768},
        )
        page = context.pages[0] if context.pages else context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=45000)

        # Da margen para que cargue o para que inicies sesión manualmente en la ventana abierta
        page.wait_for_timeout(esperar_segundos * 1000)

        info = {
            "url_final": page.url,
            "titulo": page.title(),
            "en_login": es_pantalla_login(page.url),
            "perfil": str(carpeta_perfil.resolve()),
        }
        context.close()

    return info
