"""O que o pyproject.toml nao sabe dizer: as telas do painel vao dentro do pacote.

Elas moram em `dashboard/src`, fora de `src/delegation_core`, porque o aplicativo Tauri le dali
(`frontendDist` no tauri.conf.json) e o package-data so alcanca o que esta dentro do pacote. Ate
23/12/2026 o pip nao as copiava: numa instalacao normal o daemon respondia 404 a pagina do painel.

O resto da configuracao continua no pyproject.toml. Na instalacao editavel nada e copiado: o
`dashboard_api` le `dashboard/src` do proprio checkout.
"""

import shutil
from pathlib import Path

from setuptools import setup
from setuptools.command.build_py import build_py

RAIZ = Path(__file__).resolve().parent
TELAS = RAIZ / "dashboard" / "src"


class ComAsTelasDoPainel(build_py):
    """Copia `dashboard/src` para `delegation_core/painel_web` na saida do build."""

    def _destinos(self) -> dict[Path, Path]:
        """Origem e destino de cada arquivo. O `.DS_Store` que o Finder cria fica de fora."""
        base = Path(self.build_lib) / "delegation_core" / "painel_web"
        return {f: base / f.relative_to(TELAS) for f in sorted(TELAS.rglob("*"))
                if f.is_file() and f.name != ".DS_Store"}

    def run(self):
        super().run()
        if self.editable_mode:
            return
        if not (TELAS / "index.html").is_file():
            # Sem isto o pacote sairia sem painel e ninguem saberia ate abrir a pagina.
            raise FileNotFoundError(f"dashboard files not found in {TELAS}: build from a complete checkout")
        # O setuptools reaproveita `build/lib`: tela que a fonte apagou nao pode voltar.
        shutil.rmtree(Path(self.build_lib) / "delegation_core" / "painel_web", ignore_errors=True)
        for origem, destino in self._destinos().items():
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origem, destino)


setup(cmdclass={"build_py": ComAsTelasDoPainel})
