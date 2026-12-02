import csv
import json
import sys
from pathlib import Path
from PySide6.QtCore import QDate, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from playwright.sync_api import sync_playwright

from sesion_persistente import RUTA_PERFIL_POR_DEFECTO, abrir_perfil_para_sesion

ARCHIVO_PERFILES = Path("tiendas_config.json")

PERFIL_BASE = {
    "url": "",
    "texto": "",
    "select": "",
    "fecha": "",
    "checkbox": "",
    "submit": "",
    "item": "article, .product, .producto, .item, tr",
    "titulo": "h2, h3, .titulo, .title, a",
    "precio": ".precio, .price",
    "extra": ".disponibilidad, .stock, .estado",
    "usar_titulo_attr": False,
}

PERFILES_INICIALES = {
    "Tienda Demo Libros (books.toscrape)": {
        "url": "https://books.toscrape.com/",
        "texto": "",
        "select": "",
        "fecha": "",
        "checkbox": "",
        "submit": "",
        "item": "article.product_pod",
        "titulo": "h3 a",
        "precio": "p.price_color",
        "extra": "p.instock.availability",
        "usar_titulo_attr": True,
    },
    "Tienda Personalizada 1": dict(PERFIL_BASE),
}


def cargar_perfiles() -> dict[str, dict]:
    if ARCHIVO_PERFILES.exists():
        try:
            data = json.loads(ARCHIVO_PERFILES.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data:
                return data
        except Exception:
            pass
    guardar_perfiles(PERFILES_INICIALES)
    return json.loads(json.dumps(PERFILES_INICIALES))


def guardar_perfiles(perfiles: dict[str, dict]) -> None:
    ARCHIVO_PERFILES.write_text(
        json.dumps(perfiles, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


class SesionWorker(QThread):
    estado = Signal(str)
    terminado = Signal(dict)
    error = Signal(str)

    def __init__(self, url: str, carpeta_perfil: Path, segundos: int = 25):
        super().__init__()
        self.url = url
        self.carpeta_perfil = carpeta_perfil
        self.segundos = segundos

    def run(self):
        try:
            self.estado.emit(
                f"Abriendo sesión visible ({self.segundos}s para iniciar sesión si hace falta)..."
            )
            info = abrir_perfil_para_sesion(
                url=self.url,
                carpeta_perfil=self.carpeta_perfil,
                esperar_segundos=self.segundos,
            )
            self.terminado.emit(info)
        except Exception as exc:
            self.error.emit(str(exc))


class ConsultaLoteWorker(QThread):
    progreso = Signal(str)
    tienda_completada = Signal(str, list)
    tienda_error = Signal(str, str)
    lote_finalizado = Signal(int, int)

    def __init__(
        self,
        tareas: list[tuple[str, dict]],
        filtros: dict,
        carpeta_perfil: Path,
        usar_perfil: bool = True,
        headless: bool = True,
    ):
        super().__init__()
        self.tareas = tareas
        self.filtros = filtros
        self.carpeta_perfil = carpeta_perfil
        self.usar_perfil = usar_perfil
        self.headless = headless

    def _extraer_texto(self, base, selector: str, usar_attr_title: bool = False) -> str:
        if not selector:
            return ""
        loc = base.locator(selector).first
        if loc.count() == 0:
            return ""
        if usar_attr_title:
            attr = loc.get_attribute("title")
            if attr and attr.strip():
                return attr.strip()
        try:
            return " ".join(loc.inner_text(timeout=3000).split())
        except Exception:
            return ""

    def _consultar_tienda(self, page, nombre_tienda: str, perfil: dict) -> list[dict[str, str]]:
        url = (perfil.get("url") or "").strip()
        if not url:
            raise ValueError("Sin URL configurada.")

        datos: list[dict[str, str]] = []
        self.progreso.emit(f"[{nombre_tienda}] Cargando {url}...")
        page.goto(url, wait_until="domcontentloaded", timeout=45000)

        try:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.3)")
            page.wait_for_timeout(1000)
        except Exception:
            pass

        sel_texto = (perfil.get("texto") or "").strip()
        val_texto = self.filtros.get("texto", "")
        if sel_texto and val_texto:
            loc = page.locator(sel_texto).first
            if loc.count() > 0:
                loc.fill(val_texto)

        sel_select = (perfil.get("select") or "").strip()
        val_select_texto = self.filtros.get("select_texto", "")
        val_select_idx = self.filtros.get("select_indice", 0)
        if sel_select and val_select_texto:
            loc = page.locator(sel_select).first
            if loc.count() > 0:
                try:
                    loc.select_option(label=val_select_texto)
                except Exception:
                    loc.select_option(index=val_select_idx)

        sel_fecha = (perfil.get("fecha") or "").strip()
        val_fecha = self.filtros.get("fecha", "")
        if sel_fecha and val_fecha:
            loc = page.locator(sel_fecha).first
            if loc.count() > 0:
                loc.fill(val_fecha)

        sel_check = (perfil.get("checkbox") or "").strip()
        val_check = bool(self.filtros.get("checkbox", False))
        if sel_check:
            loc = page.locator(sel_check).first
            if loc.count() > 0:
                loc.set_checked(val_check)

        sel_submit = (perfil.get("submit") or "").strip()
        if sel_submit:
            btn = page.locator(sel_submit).first
            if btn.count() > 0:
                self.progreso.emit(f"[{nombre_tienda}] Enviando filtros...")
                btn.click()

        sel_item = (perfil.get("item") or "").strip() or "article, tr"
        self.progreso.emit(f"[{nombre_tienda}] Esperando elementos ({sel_item})...")
        page.wait_for_selector(sel_item, timeout=20000)

        items = page.locator(sel_item)
        total = items.count()
        usar_title = bool(perfil.get("usar_titulo_attr", False))

        for i in range(total):
            item = items.nth(i)
            titulo = self._extraer_texto(
                item, perfil.get("titulo", ""), usar_attr_title=usar_title
            )
            precio = self._extraer_texto(item, perfil.get("precio", ""))
            extra = self._extraer_texto(item, perfil.get("extra", ""))

            if titulo or precio or extra:
                datos.append(
                    {
                        "tienda": nombre_tienda,
                        "titulo": titulo or "—",
                        "precio": precio or "—",
                        "extra": extra or "—",
                    }
                )

        if not datos:
            raise RuntimeError("No se extrajeron filas (revisa selectores o si pide login).")

        return datos

    def run(self):
        exitos = 0
        errores = 0
        total_tiendas = len(self.tareas)

        try:
            with sync_playwright() as p:
                args_chrome = ["--disable-blink-features=AutomationControlled"]
                if self.usar_perfil:
                    self.carpeta_perfil.mkdir(parents=True, exist_ok=True)
                    context = p.chromium.launch_persistent_context(
                        user_data_dir=str(self.carpeta_perfil),
                        headless=self.headless,
                        args=args_chrome,
                        viewport={"width": 1366, "height": 768},
                    )
                    browser = None
                else:
                    browser = p.chromium.launch(headless=self.headless, args=args_chrome)
                    context = browser.new_context(viewport={"width": 1366, "height": 768})

                for idx, (nombre_tienda, perfil) in enumerate(self.tareas, start=1):
                    self.progreso.emit(f"Tienda {idx}/{total_tiendas}: {nombre_tienda}")
                    page = context.new_page()
                    try:
                        filas = self._consultar_tienda(page, nombre_tienda, perfil)
                        exitos += 1
                        self.tienda_completada.emit(nombre_tienda, filas)
                    except Exception as exc:
                        errores += 1
                        msg = str(exc).splitlines()[0] if str(exc) else "Error desconocido"
                        self.tienda_error.emit(nombre_tienda, msg)
                    finally:
                        page.close()

                context.close()
                if browser:
                    browser.close()
        except Exception as exc:
            self.tienda_error.emit("Motor Playwright", str(exc))

        self.lote_finalizado.emit(exitos, errores)


class VentanaPrincipal(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Gestor Multi-Tienda + Sesión — PySide6 + Playwright")
        self.resize(1040, 700)
        self.perfiles = cargar_perfiles()
        self.resultados: list[dict[str, str]] = []
        self.worker: QThread | None = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        fila_sup = QHBoxLayout()

        # Panel izquierdo: lista de tiendas guardadas
        panel_izq = QVBoxLayout()
        panel_izq.addWidget(QLabel("Tiendas guardadas (marca para lote):"))

        self.lista_tiendas = QListWidget()
        self.lista_tiendas.setMaximumWidth(310)
        self._poblar_lista()
        self.lista_tiendas.currentItemChanged.connect(self.al_cambiar_tienda)

        fila_lista_btns = QHBoxLayout()
        btn_todas = QPushButton("Todas")
        btn_todas.clicked.connect(lambda: self._marcar_todas(Qt.Checked))
        btn_ninguna = QPushButton("Ninguna")
        btn_ninguna.clicked.connect(lambda: self._marcar_todas(Qt.Unchecked))
        btn_nueva = QPushButton("+ Tienda")
        btn_nueva.clicked.connect(self.agregar_tienda)
        fila_lista_btns.addWidget(btn_todas)
        fila_lista_btns.addWidget(btn_ninguna)
        fila_lista_btns.addWidget(btn_nueva)

        panel_izq.addWidget(self.lista_tiendas)
        panel_izq.addLayout(fila_lista_btns)
        fila_sup.addLayout(panel_izq)

        # Panel derecho: URL + Guardar URL + Sesión persistente + filtros
        panel_der = QVBoxLayout()
        form = QFormLayout()

        self.lbl_tienda = QLabel("—")
        self.input_url = QLineEdit()
        self.input_url.setPlaceholderText("URL de la tienda...")

        self.btn_guardar_url = QPushButton("Guardar URL")
        self.btn_guardar_url.clicked.connect(self.guardar_url)

        self.btn_preparar_sesion = QPushButton("Preparar Sesión")
        self.btn_preparar_sesion.clicked.connect(self.preparar_sesion_tienda)

        fila_url = QHBoxLayout()
        fila_url.addWidget(self.input_url)
        fila_url.addWidget(self.btn_guardar_url)
        fila_url.addWidget(self.btn_preparar_sesion)

        self.input_texto = QLineEdit()
        self.input_texto.setPlaceholderText("Texto de búsqueda o filtro...")

        self.combo_filtro = QComboBox()
        self.combo_filtro.addItems(["Todas", "Ofertas", "Nuevos", "Disponibles"])

        self.date_filtro = QDateEdit()
        self.date_filtro.setCalendarPopup(True)
        self.date_filtro.setDisplayFormat("yyyy-MM-dd")
        self.date_filtro.setDate(QDate.currentDate())

        self.check_filtro = QCheckBox("Marcar opción / checkbox del formulario")
        self.check_usar_perfil = QCheckBox("Reutilizar perfil de sesión guardado")
        self.check_usar_perfil.setChecked(True)
        self.check_visible = QCheckBox("Mostrar navegador durante la consulta")
        self.check_visible.setChecked(False)

        form.addRow("Tienda activa:", self.lbl_tienda)
        form.addRow("URL:", fila_url)
        form.addRow("Texto:", self.input_texto)
        form.addRow("Selección:", self.combo_filtro)
        form.addRow("Fecha:", self.date_filtro)
        form.addRow("Checkbox:", self.check_filtro)
        form.addRow("Sesión:", self.check_usar_perfil)
        form.addRow("Ventana:", self.check_visible)

        panel_der.addLayout(form)
        panel_der.addStretch()

        fila_acc = QHBoxLayout()
        self.check_acumular = QCheckBox("Acumular en tabla")
        self.btn_limpiar = QPushButton("Limpiar tabla")
        self.btn_limpiar.clicked.connect(self.limpiar_tabla)
        self.btn_consultar = QPushButton("Consultar Lote")
        self.btn_consultar.clicked.connect(self.consultar_lote)

        fila_acc.addWidget(self.check_acumular)
        fila_acc.addStretch()
        fila_acc.addWidget(self.btn_limpiar)
        fila_acc.addWidget(self.btn_consultar)
        panel_der.addLayout(fila_acc)

        fila_sup.addLayout(panel_der, stretch=1)
        layout.addLayout(fila_sup)

        # Tabla unificada
        self.tabla = QTableWidget(0, 4)
        self.tabla.setHorizontalHeaderLabels(["Tienda", "Título / Producto", "Precio", "Extra"])
        self.tabla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tabla.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        layout.addWidget(self.tabla)

        # Barra inferior
        fila_inf = QHBoxLayout()
        self.lbl_estado = QLabel(f"Configuración: {ARCHIVO_PERFILES.resolve()}")
        self.btn_exportar = QPushButton("Exportar CSV")
        self.btn_exportar.setEnabled(False)
        self.btn_exportar.clicked.connect(self.exportar_csv)

        fila_inf.addWidget(self.lbl_estado)
        fila_inf.addStretch()
        fila_inf.addWidget(self.btn_exportar)
        layout.addLayout(fila_inf)

        if self.lista_tiendas.count() > 0:
            self.lista_tiendas.setCurrentRow(0)
            self.al_cambiar_tienda(self.lista_tiendas.currentItem(), None)

    def _poblar_lista(self, nombre_seleccionar: str | None = None):
        self.lista_tiendas.clear()
        for nombre in self.perfiles.keys():
            item = QListWidgetItem(nombre)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            estado = Qt.Checked if "Demo Libros" in nombre else Qt.Unchecked
            item.setCheckState(estado)
            self.lista_tiendas.addItem(item)
            if nombre_seleccionar and nombre == nombre_seleccionar:
                self.lista_tiendas.setCurrentItem(item)
                item.setCheckState(Qt.Checked)

    def _marcar_todas(self, estado: Qt.CheckState):
        for i in range(self.lista_tiendas.count()):
            self.lista_tiendas.item(i).setCheckState(estado)

    def al_cambiar_tienda(self, actual: QListWidgetItem | None, _anterior):
        if not actual:
            self.lbl_tienda.setText("—")
            self.input_url.clear()
            return
        nombre = actual.text()
        self.lbl_tienda.setText(nombre)
        self.input_url.setText(self.perfiles.get(nombre, {}).get("url", ""))

    def agregar_tienda(self):
        nombre, ok = QInputDialog.getText(self, "Nueva tienda", "Nombre de la tienda:")
        nombre = (nombre or "").strip()
        if not ok or not nombre:
            return
        if nombre in self.perfiles:
            QMessageBox.warning(self, "Aviso", f"Ya existe '{nombre}'.")
            return
        self.perfiles[nombre] = dict(PERFIL_BASE)
        self.perfiles[nombre]["url"] = self.input_url.text().strip()
        guardar_perfiles(self.perfiles)
        self._poblar_lista(nombre_seleccionar=nombre)
        self.lbl_estado.setText(f"Tienda '{nombre}' agregada a {ARCHIVO_PERFILES.name}.")

    def guardar_url(self):
        actual = self.lista_tiendas.currentItem()
        if not actual:
            return
        nombre = actual.text()
        if nombre not in self.perfiles:
            self.perfiles[nombre] = dict(PERFIL_BASE)
        self.perfiles[nombre]["url"] = self.input_url.text().strip()
        guardar_perfiles(self.perfiles)
        self.lbl_estado.setText(f"URL guardada para '{nombre}' en {ARCHIVO_PERFILES.name}.")
        QMessageBox.information(self, "Guardado", f"URL guardada para '{nombre}'.")

    def preparar_sesion_tienda(self):
        url = self.input_url.text().strip()
        if not url:
            QMessageBox.warning(self, "Falta URL", "Ingresa o selecciona una URL para preparar la sesión.")
            return

        self._bloquear_controles(True)
        self.worker = SesionWorker(url=url, carpeta_perfil=RUTA_PERFIL_POR_DEFECTO, segundos=25)
        self.worker.estado.connect(self.lbl_estado.setText)
        self.worker.terminado.connect(self._on_sesion_lista)
        self.worker.error.connect(self._on_error_worker)
        self.worker.start()

    def _on_sesion_lista(self, info: dict):
        self._bloquear_controles(False)
        estado_login = "Sigue en login" if info.get("en_login") else "Fuera de login"
        self.lbl_estado.setText(f"Sesión guardada ({estado_login}) — {info.get('url_final', '')}")

    def limpiar_tabla(self):
        self.resultados.clear()
        self.tabla.setRowCount(0)
        self.btn_exportar.setEnabled(False)
        self.lbl_estado.setText("Tabla limpiada.")

    def _agregar_filas(self, filas: list[dict[str, str]]):
        for item in filas:
            self.resultados.append(item)
            f = self.tabla.rowCount()
            self.tabla.insertRow(f)
            self.tabla.setItem(f, 0, QTableWidgetItem(item["tienda"]))
            self.tabla.setItem(f, 1, QTableWidgetItem(item["titulo"]))
            self.tabla.setItem(f, 2, QTableWidgetItem(item["precio"]))
            self.tabla.setItem(f, 3, QTableWidgetItem(item["extra"]))
        self.btn_exportar.setEnabled(bool(self.resultados))

    def consultar_lote(self):
        tareas: list[tuple[str, dict]] = []
        actual = self.lista_tiendas.currentItem()
        nombre_actual = actual.text() if actual else ""
        url_actual = self.input_url.text().strip()

        for i in range(self.lista_tiendas.count()):
            item = self.lista_tiendas.item(i)
            if item.checkState() == Qt.Checked:
                nombre = item.text()
                perfil = dict(self.perfiles.get(nombre, {}))
                if nombre == nombre_actual and url_actual:
                    perfil["url"] = url_actual
                tareas.append((nombre, perfil))

        if not tareas:
            QMessageBox.warning(self, "Sin selección", "Marca al menos una tienda en la lista.")
            return

        if not self.check_acumular.isChecked():
            self.resultados.clear()
            self.tabla.setRowCount(0)
            self.btn_exportar.setEnabled(False)

        filtros = {
            "texto": self.input_texto.text().strip(),
            "select_texto": self.combo_filtro.currentText().strip(),
            "select_indice": self.combo_filtro.currentIndex(),
            "fecha": self.date_filtro.date().toString("yyyy-MM-dd"),
            "checkbox": self.check_filtro.isChecked(),
        }

        self._bloquear_controles(True)
        self.worker = ConsultaLoteWorker(
            tareas=tareas,
            filtros=filtros,
            carpeta_perfil=RUTA_PERFIL_POR_DEFECTO,
            usar_perfil=self.check_usar_perfil.isChecked(),
            headless=not self.check_visible.isChecked(),
        )
        self.worker.progreso.connect(self.lbl_estado.setText)
        self.worker.tienda_completada.connect(self._on_tienda_ok)
        self.worker.tienda_error.connect(self._on_tienda_err)
        self.worker.lote_finalizado.connect(self._on_lote_fin)
        self.worker.start()

    def _on_tienda_ok(self, nombre: str, filas: list[dict[str, str]]):
        self._agregar_filas(filas)
        self.lbl_estado.setText(f"{nombre}: +{len(filas)} filas (total: {len(self.resultados)}).")

    def _on_tienda_err(self, nombre: str, mensaje: str):
        self.lbl_estado.setText(f"[{nombre}] {mensaje}")

    def _on_lote_fin(self, exitos: int, errores: int):
        self._bloquear_controles(False)
        self.btn_exportar.setEnabled(bool(self.resultados))
        self.lbl_estado.setText(
            f"Listo — Exitosas: {exitos}, Fallidas: {errores}, Total filas: {len(self.resultados)}."
        )

    def _on_error_worker(self, mensaje: str):
        self._bloquear_controles(False)
        self.lbl_estado.setText("Error en el proceso.")
        QMessageBox.critical(self, "Error", mensaje)

    def _bloquear_controles(self, ocupado: bool):
        self.btn_consultar.setEnabled(not ocupado)
        self.btn_preparar_sesion.setEnabled(not ocupado)
        self.btn_guardar_url.setEnabled(not ocupado)

    def exportar_csv(self):
        if not self.resultados:
            return
        ruta, _ = QFileDialog.getSaveFileName(
            self, "Guardar CSV", "resultados_lote.csv", "Archivos CSV (*.csv)"
        )
        if not ruta:
            return
        with open(ruta, mode="w", newline="", encoding="utf-8-sig") as f:
            escritor = csv.DictWriter(f, fieldnames=["tienda", "titulo", "precio", "extra"])
            escritor.writeheader()
            escritor.writerows(self.resultados)
        QMessageBox.information(self, "Exportado", f"Guardado en:\n{ruta}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ventana = VentanaPrincipal()
    ventana.show()
    sys.exit(app.exec())
