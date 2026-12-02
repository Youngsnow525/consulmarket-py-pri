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

PERFILES_POR_DEFECTO = {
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
    "Temu (ajustar selectores)": {
        "url": "https://www.temu.com/",
        "texto": "",
        "select": "",
        "fecha": "",
        "checkbox": "",
        "submit": "",
        "item": "[data-testid='product-item'], div[class*='goods'], article",
        "titulo": "a[title], h2, h3",
        "precio": "[class*='price']",
        "extra": "",
        "usar_titulo_attr": True,
    },
    "Tienda Personalizada 1": dict(PERFIL_BASE),
    "Tienda Personalizada 2": dict(PERFIL_BASE),
}


def cargar_perfiles() -> dict[str, dict]:
    if ARCHIVO_PERFILES.exists():
        try:
            data = json.loads(ARCHIVO_PERFILES.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data:
                return data
        except Exception as exc:
            print(f"[Aviso] No se pudo leer {ARCHIVO_PERFILES}: {exc}")

    guardar_perfiles_en_disco(PERFILES_POR_DEFECTO)
    return json.loads(json.dumps(PERFILES_POR_DEFECTO))


def guardar_perfiles_en_disco(perfiles: dict[str, dict]) -> None:
    ARCHIVO_PERFILES.write_text(
        json.dumps(perfiles, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


class LoteTiendasWorker(QThread):
    progreso = Signal(str)
    tienda_completada = Signal(str, list)
    tienda_error = Signal(str, str)
    lote_finalizado = Signal(int, int)

    def __init__(
        self,
        tareas: list[tuple[str, dict]],
        filtros_comunes: dict,
        headless: bool = True,
    ):
        super().__init__()
        self.tareas = tareas
        self.filtros = filtros_comunes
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

    def _consultar_una_tienda(self, page, nombre_tienda: str, perfil: dict) -> list[dict[str, str]]:
        url = (perfil.get("url") or "").strip()
        if not url:
            raise ValueError(f"La tienda '{nombre_tienda}' no tiene URL configurada.")

        datos: list[dict[str, str]] = []
        self.progreso.emit(f"[{nombre_tienda}] Abriendo {url}...")
        page.goto(url, wait_until="domcontentloaded", timeout=45000)

        # Pequeño scroll para activar carga diferida en sitios grandes
        try:
            page.evaluate("window.scrollTo(0, document.body.scrollHeight * 0.35)")
            page.wait_for_timeout(1200)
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
                self.progreso.emit(f"[{nombre_tienda}] Enviando búsqueda...")
                btn.click()

        sel_item = (perfil.get("item") or "").strip() or "article, tr"
        self.progreso.emit(f"[{nombre_tienda}] Buscando elementos ({sel_item})...")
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
            raise RuntimeError(
                "Se detectaron contenedores pero no se pudo extraer texto (posible bloqueo antibot o selector distinto)."
            )

        return datos

    def run(self):
        exitos = 0
        errores = 0
        total_tiendas = len(self.tareas)

        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(
                    headless=self.headless,
                    args=["--disable-blink-features=AutomationControlled"],
                )
                context = browser.new_context(
                    user_agent=(
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "AppleWebKit/537.36 (KHTML, like Gecko) "
                        "Chrome/131.0.0.0 Safari/537.36"
                    ),
                    viewport={"width": 1366, "height": 768},
                )

                for idx, (nombre_tienda, perfil) in enumerate(self.tareas, start=1):
                    self.progreso.emit(f"Tienda {idx}/{total_tiendas}: {nombre_tienda}")
                    page = context.new_page()
                    try:
                        filas = self._consultar_una_tienda(page, nombre_tienda, perfil)
                        exitos += 1
                        self.tienda_completada.emit(nombre_tienda, filas)
                    except Exception as exc:
                        errores += 1
                        msg = str(exc).splitlines()[0] if str(exc) else "Error desconocido"
                        self.tienda_error.emit(nombre_tienda, msg)
                    finally:
                        page.close()

                context.close()
                browser.close()
        except Exception as exc:
            self.tienda_error.emit("Navegador", str(exc))

        self.lote_finalizado.emit(exitos, errores)


class VentanaLoteTiendas(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Consulta en Lote Multi-Tienda — PySide6 + Playwright")
        self.resize(1020, 680)
        self.perfiles = cargar_perfiles()
        self.resultados: list[dict[str, str]] = []
        self.worker: LoteTiendasWorker | None = None

        central = QWidget()
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)

        fila_superior = QHBoxLayout()

        # Panel izquierdo: tiendas en lote
        panel_tiendas = QVBoxLayout()
        panel_tiendas.addWidget(QLabel("Tiendas guardadas (marca para lote):"))

        self.lista_tiendas = QListWidget()
        self.lista_tiendas.setMaximumWidth(310)
        self._poblar_lista_tiendas()
        self.lista_tiendas.currentItemChanged.connect(self.sincronizar_url_con_seleccion)

        fila_sel_btns = QHBoxLayout()
        btn_marcar_todas = QPushButton("Marcar todas")
        btn_marcar_todas.clicked.connect(lambda: self._cambiar_estado_todas(Qt.Checked))
        btn_desmarcar_todas = QPushButton("Ninguna")
        btn_desmarcar_todas.clicked.connect(lambda: self._cambiar_estado_todas(Qt.Unchecked))
        btn_nueva_tienda = QPushButton("+ Nueva")
        btn_nueva_tienda.clicked.connect(self.crear_nueva_tienda)
        fila_sel_btns.addWidget(btn_marcar_todas)
        fila_sel_btns.addWidget(btn_desmarcar_todas)
        fila_sel_btns.addWidget(btn_nueva_tienda)

        panel_tiendas.addWidget(self.lista_tiendas)
        panel_tiendas.addLayout(fila_sel_btns)
        fila_superior.addLayout(panel_tiendas)

        # Panel derecho: URL con botón Guardar + filtros
        panel_filtros = QVBoxLayout()
        form = QFormLayout()

        self.lbl_tienda_enfocada = QLabel("—")
        self.input_url = QLineEdit()
        self.input_url.setPlaceholderText("Pega aquí la URL y pulsa 'Guardar URL'...")

        self.btn_guardar_url = QPushButton("Guardar URL")
        self.btn_guardar_url.clicked.connect(self.guardar_url_en_perfil)

        fila_url_edit = QHBoxLayout()
        fila_url_edit.addWidget(self.input_url)
        fila_url_edit.addWidget(self.btn_guardar_url)

        self.input_texto = QLineEdit()
        self.input_texto.setPlaceholderText("Texto de búsqueda o filtro común...")

        self.combo_filtro = QComboBox()
        self.combo_filtro.addItems(["Todas", "Ofertas", "Nuevos", "Disponibles"])

        self.date_filtro = QDateEdit()
        self.date_filtro.setCalendarPopup(True)
        self.date_filtro.setDisplayFormat("yyyy-MM-dd")
        self.date_filtro.setDate(QDate.currentDate())

        self.check_filtro = QCheckBox("Solo con stock / marcar opción")
        self.check_visible = QCheckBox("Mostrar ventana del navegador (útil en tiendas estrictas)")
        self.check_visible.setChecked(False)

        form.addRow("Tienda enfocada:", self.lbl_tienda_enfocada)
        form.addRow("URL:", fila_url_edit)
        form.addRow("Búsqueda (Texto):", self.input_texto)
        form.addRow("Categoría (Select):", self.combo_filtro)
        form.addRow("Fecha:", self.date_filtro)
        form.addRow("Opción (Checkbox):", self.check_filtro)
        form.addRow("Modo navegador:", self.check_visible)

        panel_filtros.addLayout(form)
        panel_filtros.addStretch()

        fila_acciones = QHBoxLayout()
        self.check_acumular = QCheckBox("Acumular resultados")
        self.btn_limpiar = QPushButton("Limpiar tabla")
        self.btn_limpiar.clicked.connect(self.limpiar_resultados)

        self.btn_consultar_lote = QPushButton("Consultar Tiendas Seleccionadas")
        self.btn_consultar_lote.clicked.connect(self.iniciar_consulta_lote)

        fila_acciones.addWidget(self.check_acumular)
        fila_acciones.addStretch()
        fila_acciones.addWidget(self.btn_limpiar)
        fila_acciones.addWidget(self.btn_consultar_lote)
        panel_filtros.addLayout(fila_acciones)

        fila_superior.addLayout(panel_filtros, stretch=1)
        layout.addLayout(fila_superior)

        # Tabla de resultados
        self.tabla = QTableWidget(0, 4)
        self.tabla.setHorizontalHeaderLabels(["Tienda", "Título / Producto", "Precio", "Extra"])
        self.tabla.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tabla.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.tabla.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        layout.addWidget(self.tabla)

        # Barra inferior
        fila_inferior = QHBoxLayout()
        self.lbl_estado = QLabel(f"URLs guardadas en {ARCHIVO_PERFILES.resolve()}.")
        self.btn_exportar = QPushButton("Exportar CSV")
        self.btn_exportar.setEnabled(False)
        self.btn_exportar.clicked.connect(self.exportar_csv)

        fila_inferior.addWidget(self.lbl_estado)
        fila_inferior.addStretch()
        fila_inferior.addWidget(self.btn_exportar)
        layout.addLayout(fila_inferior)

        if self.lista_tiendas.count() > 0:
            self.lista_tiendas.setCurrentRow(0)
            self.sincronizar_url_con_seleccion(self.lista_tiendas.currentItem(), None)

    def _poblar_lista_tiendas(self, seleccionar_nombre: str | None = None):
        self.lista_tiendas.clear()
        for nombre in self.perfiles.keys():
            item = QListWidgetItem(nombre)
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            estado = Qt.Checked if "Demo Libros" in nombre else Qt.Unchecked
            item.setCheckState(estado)
            self.lista_tiendas.addItem(item)
            if seleccionar_nombre and nombre == seleccionar_nombre:
                self.lista_tiendas.setCurrentItem(item)
                item.setCheckState(Qt.Checked)

    def crear_nueva_tienda(self):
        nombre, ok = QInputDialog.getText(
            self,
            "Nueva tienda",
            "Nombre de la tienda o perfil:",
        )
        nombre = (nombre or "").strip()
        if not ok or not nombre:
            return
        if nombre in self.perfiles:
            QMessageBox.warning(self, "Duplicado", f"Ya existe una tienda llamada '{nombre}'.")
            return

        self.perfiles[nombre] = dict(PERFIL_BASE)
        self.perfiles[nombre]["url"] = self.input_url.text().strip()
        guardar_perfiles_en_disco(self.perfiles)
        self._poblar_lista_tiendas(seleccionar_nombre=nombre)
        self.lbl_estado.setText(f"Tienda '{nombre}' creada y guardada.")

    def _cambiar_estado_todas(self, estado: Qt.CheckState):
        for i in range(self.lista_tiendas.count()):
            self.lista_tiendas.item(i).setCheckState(estado)

    def sincronizar_url_con_seleccion(self, actual: QListWidgetItem | None, _anterior):
        if not actual:
            self.lbl_tienda_enfocada.setText("—")
            self.input_url.clear()
            return
        nombre = actual.text()
        self.lbl_tienda_enfocada.setText(nombre)
        perfil = self.perfiles.get(nombre, {})
        self.input_url.setText(perfil.get("url", ""))

    def guardar_url_en_perfil(self):
        actual = self.lista_tiendas.currentItem()
        if not actual:
            QMessageBox.warning(self, "Sin selección", "Selecciona una tienda en la lista.")
            return

        nombre = actual.text()
        url_nueva = self.input_url.text().strip()

        if nombre not in self.perfiles:
            self.perfiles[nombre] = dict(PERFIL_BASE)

        self.perfiles[nombre]["url"] = url_nueva
        guardar_perfiles_en_disco(self.perfiles)

        self.lbl_estado.setText(f"URL guardada para '{nombre}' en {ARCHIVO_PERFILES.name}.")
        QMessageBox.information(
            self,
            "URL guardada",
            f"La URL para '{nombre}' quedó guardada en:\n{ARCHIVO_PERFILES.resolve()}",
        )

    def limpiar_resultados(self):
        self.resultados.clear()
        self.tabla.setRowCount(0)
        self.btn_exportar.setEnabled(False)
        self.lbl_estado.setText("Tabla limpiada.")

    def _agregar_filas_a_tabla(self, nuevas_filas: list[dict[str, str]]):
        for item in nuevas_filas:
            self.resultados.append(item)
            fila = self.tabla.rowCount()
            self.tabla.insertRow(fila)
            self.tabla.setItem(fila, 0, QTableWidgetItem(item["tienda"]))
            self.tabla.setItem(fila, 1, QTableWidgetItem(item["titulo"]))
            self.tabla.setItem(fila, 2, QTableWidgetItem(item["precio"]))
            self.tabla.setItem(fila, 3, QTableWidgetItem(item["extra"]))

        self.btn_exportar.setEnabled(bool(self.resultados))

    def iniciar_consulta_lote(self):
        tareas: list[tuple[str, dict]] = []
        actual = self.lista_tiendas.currentItem()
        nombre_actual = actual.text() if actual else ""
        url_actual_editada = self.input_url.text().strip()

        for i in range(self.lista_tiendas.count()):
            item = self.lista_tiendas.item(i)
            if item.checkState() == Qt.Checked:
                nombre = item.text()
                perfil_copia = dict(self.perfiles.get(nombre, {}))
                if nombre == nombre_actual and url_actual_editada:
                    perfil_copia["url"] = url_actual_editada
                tareas.append((nombre, perfil_copia))

        if not tareas:
            QMessageBox.warning(
                self,
                "Sin tiendas seleccionadas",
                "Marca al menos una tienda en la lista para consultar.",
            )
            return

        if not self.check_acumular.isChecked():
            self.resultados.clear()
            self.tabla.setRowCount(0)
            self.btn_exportar.setEnabled(False)

        filtros_comunes = {
            "texto": self.input_texto.text().strip(),
            "select_texto": self.combo_filtro.currentText().strip(),
            "select_indice": self.combo_filtro.currentIndex(),
            "fecha": self.date_filtro.date().toString("yyyy-MM-dd"),
            "checkbox": self.check_filtro.isChecked(),
        }

        self.btn_consultar_lote.setEnabled(False)
        self.worker = LoteTiendasWorker(
            tareas=tareas,
            filtros_comunes=filtros_comunes,
            headless=not self.check_visible.isChecked(),
        )
        self.worker.progreso.connect(self.lbl_estado.setText)
        self.worker.tienda_completada.connect(self._on_tienda_completada)
        self.worker.tienda_error.connect(self._on_tienda_error)
        self.worker.lote_finalizado.connect(self._on_lote_finalizado)
        self.worker.start()

    def _on_tienda_completada(self, nombre_tienda: str, filas: list[dict[str, str]]):
        self._agregar_filas_a_tabla(filas)
        self.lbl_estado.setText(
            f"{nombre_tienda}: +{len(filas)} filas (total: {len(self.resultados)})."
        )

    def _on_tienda_error(self, nombre_tienda: str, mensaje: str):
        self.lbl_estado.setText(f"[{nombre_tienda}] {mensaje}")

    def _on_lote_finalizado(self, exitos: int, errores: int):
        self.btn_consultar_lote.setEnabled(True)
        self.btn_exportar.setEnabled(bool(self.resultados))
        self.lbl_estado.setText(
            f"Finalizado — Exitosas: {exitos}, Fallidas/bloqueadas: {errores}, Total filas: {len(self.resultados)}."
        )

    def exportar_csv(self):
        if not self.resultados:
            return

        ruta, _ = QFileDialog.getSaveFileName(
            self,
            "Guardar CSV unificado",
            "resultados_lote_tiendas.csv",
            "Archivos CSV (*.csv)",
        )
        if not ruta:
            return

        with open(ruta, mode="w", newline="", encoding="utf-8-sig") as f:
            escritor = csv.DictWriter(f, fieldnames=["tienda", "titulo", "precio", "extra"])
            escritor.writeheader()
            escritor.writerows(self.resultados)

        QMessageBox.information(self, "Exportado", f"Resultados guardados en:\n{ruta}")


if __name__ == "__main__":
    app = QApplication(sys.argv)
    ventana = VentanaLoteTiendas()
    ventana.show()
    sys.exit(app.exec())
     
