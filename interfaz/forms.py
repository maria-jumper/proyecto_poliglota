from django import forms

MIN_REGISTROS, MAX_REGISTROS = 1, 50
MAX_BYTES_SCRIPT = 1024 * 1024


class FormularioEjecucion(forms.Form):
    archivo = forms.FileField(required=False, label="Archivo .sql")
    script = forms.CharField(required=False, widget=forms.Textarea, label="Contenido del script")
    registros = forms.IntegerField(
        min_value=MIN_REGISTROS, max_value=MAX_REGISTROS, initial=5,
        label="Registros por tabla",
        error_messages={
            "min_value": f"Debe ser al menos {MIN_REGISTROS}.",
            "max_value": f"Máximo {MAX_REGISTROS} registros por tabla.",
            "invalid": "Escribe un número entero.",
            "required": "Indica cuántos registros generar.",
        },
    )

    def clean_archivo(self):
        archivo = self.cleaned_data.get("archivo")
        if not archivo:
            return None
        if not archivo.name.lower().endswith(".sql"):
            raise forms.ValidationError("Solo se aceptan archivos con extensión .sql")
        if archivo.size > MAX_BYTES_SCRIPT:
            raise forms.ValidationError("El archivo supera 1 MB.")
        return archivo

    def clean(self):
        datos = super().clean()
        texto = (datos.get("script") or "").strip()
        archivo = datos.get("archivo")
        if not texto and archivo:
            crudo = archivo.read()
            for codificacion in ("utf-8-sig", "latin-1"):
                try:
                    texto = crudo.decode(codificacion).strip()
                    break
                except UnicodeDecodeError:
                    continue
        if not texto:
            raise forms.ValidationError("Carga un archivo .sql o escribe el script antes de ejecutar.")
        datos["sql"] = texto
        datos["nombre_archivo"] = archivo.name if archivo else "script_escrito.sql"
        return datos
