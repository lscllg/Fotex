#!/usr/bin/env python3
"""
Conversor de exercícios: da foto para o LaTeX.

Lê fotos (ou PDFs escaneados) de listas de exercícios, usa um modelo de IA com
visão para transcrever os enunciados e gera um documento LaTeX numerado
("Exercício 1", "Exercício 2", ...). Com --resolver, acrescenta uma resolução
comentada após cada exercício.

Funciona com o Gemini (Google, tem plano gratuito) ou com o Claude (Anthropic).
O provedor é escolhido pela chave que estiver definida no terminal:
    GEMINI_API_KEY     -> Gemini
    ANTHROPIC_API_KEY  -> Claude

Uso rápido:
    python conversor.py lista.jpg
    python conversor.py pasta_de_fotos/ -o lista3.tex --titulo "Lista 3 - Circuitos" --pdf
    python conversor.py lista.pdf --resolver
"""

from __future__ import annotations

import argparse
import base64
import csv
import io
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image, ImageOps
except ImportError:
    sys.exit("Faltam dependências. Rode:  pip install -r requirements.txt")

MODELOS_PADRAO = {
    "gemini": "gemini-flash-latest",   # apelido que sempre aponta para o Flash mais recente
    "claude": "claude-sonnet-5-5",
}
LADO_MAXIMO_PX = 2000          # reduz fotos grandes do celular (economiza tokens e evita limite de tamanho)
EXTENSOES_IMAGEM = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
HISTORICO = Path(__file__).with_name("historico.csv")

# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

PROMPT_TRANSCRICAO = r"""Você recebe a imagem de UMA página de uma lista de exercícios (curso técnico/engenharia).
Transcreva TODOS os enunciados para LaTeX, fielmente, sem resolver nada.

FORMATO DA RESPOSTA (obrigatório):
- Antes de cada exercício, escreva sozinha numa linha a marca:  %%% EXERCICIO
- Se o PRIMEIRO trecho da página for a continuação de um exercício que começou na página anterior,
  use no lugar dela a marca:  %%% CONTINUACAO
- Depois de cada marca, o corpo do exercício em LaTeX.
- Responda somente com isso: nada de explicações, nada de ``` e nada de preâmbulo.

REGRAS DE TRANSCRIÇÃO:
- NÃO escreva o número do exercício (o programa numera sozinho). Remova "1)", "Questão 2", "Ex. 3" etc.
- Itens a), b), c) -> \begin{enumerate}[label=\alph*)] \item ... \end{enumerate}
- Matemática inline em $...$; equações em destaque em \[ ... \]. Use amsmath.
- Unidades com espaço fino: $10\,\Omega$, $5\,\mathrm{mA}$, $220\,\mathrm{V}$.
- Escape caracteres especiais do texto: \%, \&, \#, \_.
- Trecho ilegível ou duvidoso: \incerto{melhor palpite}. Não invente.
- Figura, circuito, gráfico ou tabela desenhada que não dá para transcrever: \figura{descrição curta do que aparece, com os valores visíveis}.
- Tabelas simples podem ser transcritas com tabular.
- Pacotes disponíveis: amsmath, amssymb, enumitem, xcolor, graphicx. Não use outros.
- Ignore cabeçalho da escola, nome do professor, rodapé e número de página.
- Se a página não tiver nenhum exercício, responda apenas: %%% VAZIO
"""

PROMPT_RESOLUCAO = r"""Resolva o exercício abaixo passo a passo, como um monitor explicando para um estudante de curso técnico.
- Responda em português, em LaTeX (só o corpo, sem preâmbulo, sem ```).
- Mostre as fórmulas usadas, as substituições com unidades e o raciocínio de cada etapa.
- Destaque cada resposta final com \boxed{...} dentro de modo matemático.
- Se houver itens a), b), c), resolva cada um separadamente com \paragraph{a)} etc.
- Se o enunciado depender de uma figura que você não vê (\figura{...}), use a descrição e diga quais hipóteses assumiu.
- Pacotes disponíveis: amsmath, amssymb, enumitem, xcolor. Não use outros.

ENUNCIADO:
"""

# ---------------------------------------------------------------------------
# Modelo LaTeX
# ---------------------------------------------------------------------------

PREAMBULO = r"""\documentclass[11pt,a4paper]{article}
\usepackage[utf8]{inputenc}
\usepackage[T1]{fontenc}
\usepackage[brazilian]{babel}
\usepackage[margin=2.5cm]{geometry}
\usepackage{amsmath,amssymb}
\usepackage{enumitem}
\usepackage{xcolor}
\usepackage{graphicx}

% Trechos que a IA não conseguiu ler com certeza aparecem em vermelho para revisão
\newcommand{\incerto}[1]{\textcolor{red}{\textbf{[?]}\,#1}}
% Figuras que não dá para transcrever viram uma caixa com a descrição
\newcommand{\figura}[1]{\par\smallskip\noindent\fbox{\parbox{\dimexpr\linewidth-2\fboxsep-2\fboxrule\relax}{\centering\small\textit{Figura: #1}}}\par\smallskip}

\setlength{\parindent}{0pt}
\setlength{\parskip}{6pt}

\begin{document}
"""

# ---------------------------------------------------------------------------
# Entrada: fotos e PDFs -> lista de páginas (bytes PNG/JPEG)
# ---------------------------------------------------------------------------


def ordem_natural(caminho: Path):
    """Ordena 'foto2' antes de 'foto10'."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", caminho.name)]


def coletar_arquivos(entradas: list[str]) -> list[Path]:
    arquivos: list[Path] = []
    for entrada in entradas:
        p = Path(entrada)
        if p.is_dir():
            filhos = [f for f in p.iterdir() if f.suffix.lower() in EXTENSOES_IMAGEM | {".pdf"}]
            arquivos.extend(sorted(filhos, key=ordem_natural))
        elif p.is_file():
            arquivos.append(p)
        else:
            sys.exit(f"Arquivo ou pasta não encontrado: {entrada}")
    if not arquivos:
        sys.exit("Nenhuma imagem ou PDF encontrado.")
    return arquivos


def preparar_imagem(img: Image.Image) -> tuple[bytes, str]:
    """Corrige rotação da foto (EXIF), reduz o tamanho e devolve JPEG."""
    img = ImageOps.exif_transpose(img)          # fotos de celular costumam vir "deitadas"
    if img.mode not in ("RGB", "L"):
        img = img.convert("RGB")
    img.thumbnail((LADO_MAXIMO_PX, LADO_MAXIMO_PX))
    buffer = io.BytesIO()
    img.save(buffer, format="JPEG", quality=90)
    return buffer.getvalue(), "image/jpeg"


def paginas_de(arquivo: Path) -> list[tuple[bytes, str, str]]:
    """Devolve [(bytes, media_type, rótulo)] para cada página do arquivo."""
    if arquivo.suffix.lower() == ".pdf":
        try:
            import pymupdf
        except ImportError:
            sys.exit("Para ler PDF, instale: pip install pymupdf")
        paginas = []
        with pymupdf.open(arquivo) as doc:
            for i, pagina in enumerate(doc, start=1):
                pix = pagina.get_pixmap(dpi=200)
                img = Image.open(io.BytesIO(pix.tobytes("png")))
                dados, tipo = preparar_imagem(img)
                paginas.append((dados, tipo, f"{arquivo.name} p.{i}"))
        return paginas
    with Image.open(arquivo) as img:
        dados, tipo = preparar_imagem(img)
    return [(dados, tipo, arquivo.name)]


# ---------------------------------------------------------------------------
# IA
# ---------------------------------------------------------------------------


def limpar_resposta(texto: str) -> str:
    """Remove cercas ``` e preâmbulos que o modelo às vezes coloca mesmo pedindo que não."""
    texto = re.sub(r"^```[a-zA-Z]*\s*$", "", texto, flags=re.MULTILINE)
    texto = re.sub(r"\\documentclass.*?\\begin\{document\}", "", texto, flags=re.DOTALL)
    texto = texto.replace(r"\end{document}", "")
    return texto.strip()


class ErroIA(Exception):
    """Erro vindo da API de IA, com mensagem já em português."""


def escolher_provedor(pedido: str) -> str:
    if pedido != "auto":
        return pedido
    if os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"):
        return "gemini"
    if os.environ.get("ANTHROPIC_API_KEY"):
        return "claude"
    sys.exit(
        "Nenhuma chave de API encontrada. No PowerShell, rode por exemplo:\n"
        '    $env:GEMINI_API_KEY = "sua-chave"\n'
        "e depois rode o conversor de novo (veja o README)."
    )


def criar_cliente(provedor: str):
    if provedor == "gemini":
        try:
            from google import genai
        except ImportError:
            sys.exit("Falta a biblioteca do Gemini. Rode:  pip install -r requirements.txt")
        return genai.Client()
    try:
        import anthropic
    except ImportError:
        sys.exit("Falta a biblioteca do Claude. Rode:  pip install anthropic")
    return anthropic.Anthropic()


def _chamar_gemini(cliente, modelo, imagem, texto, max_tokens):
    from google.genai import errors, types
    partes = []
    if imagem:
        dados, tipo = imagem
        partes.append(types.Part.from_bytes(data=dados, mime_type=tipo))
    partes.append(texto)
    try:
        resposta = cliente.models.generate_content(
            model=modelo,
            contents=partes,
            config=types.GenerateContentConfig(max_output_tokens=max_tokens, temperature=0.2),
        )
    except errors.APIError as e:
        if e.code == 429:
            raise ErroIA("limite", "Limite do plano gratuito atingido (muitas requisições).") from e
        if e.code == 404:
            raise ErroIA("modelo", f"Modelo '{modelo}' não encontrado. Use --listar-modelos para ver os disponíveis.") from e
        if e.code in (400, 401, 403) and "key" in str(e).lower():
            raise ErroIA("chave", "Chave do Gemini inválida. Confira a GEMINI_API_KEY.") from e
        raise ErroIA("outro", f"Erro do Gemini ({e.code}): {e.message}") from e
    except Exception as e:  # sem internet, proxy, timeout...
        raise ErroIA("outro", f"Falha de conexão com o Gemini: {e}") from e
    return resposta.text or ""


def _chamar_claude(cliente, modelo, imagem, texto, max_tokens):
    import anthropic
    conteudo = []
    if imagem:
        dados, tipo = imagem
        conteudo.append({"type": "image", "source": {
            "type": "base64", "media_type": tipo, "data": base64.b64encode(dados).decode()}})
    conteudo.append({"type": "text", "text": texto})
    try:
        resposta = cliente.messages.create(
            model=modelo, max_tokens=max_tokens,
            messages=[{"role": "user", "content": conteudo}],
        )
    except anthropic.RateLimitError as e:
        raise ErroIA("limite", "Limite de requisições atingido.") from e
    except anthropic.APIError as e:
        raise ErroIA("outro", f"Erro do Claude: {e}") from e
    except Exception as e:
        raise ErroIA("outro", f"Falha de conexão com o Claude: {e}") from e
    return "".join(b.text for b in resposta.content if b.type == "text")


def chamar_modelo(cliente, provedor: str, modelo: str, imagem, texto: str, max_tokens: int = 4000) -> str:
    """Chama a IA; no limite do plano gratuito, espera e tenta de novo (até 3 vezes)."""
    funcao = _chamar_gemini if provedor == "gemini" else _chamar_claude
    for tentativa in range(4):
        try:
            return funcao(cliente, modelo, imagem, texto, max_tokens)
        except ErroIA as e:
            if e.args[0] != "limite" or tentativa == 3:
                raise
            espera = 30 * (tentativa + 1)
            print(f"      {e.args[1]} Esperando {espera} s e tentando de novo...")
            time.sleep(espera)


def transcrever_pagina(cliente, provedor: str, modelo: str, dados: bytes, tipo: str) -> str:
    return limpar_resposta(chamar_modelo(cliente, provedor, modelo, (dados, tipo), PROMPT_TRANSCRICAO))


def separar_exercicios(texto: str) -> list[tuple[str, str]]:
    """
    Divide a resposta nas marcas %%% EXERCICIO / %%% CONTINUACAO.
    Devolve [(tipo, corpo)], tipo = 'novo' ou 'continuacao'.

    Por que marcas de texto e não JSON? LaTeX está cheio de barras invertidas, e em JSON
    "\frac", "\theta", "\beta" viram caracteres de controle (\f, \t, \b) e corrompem
    as fórmulas sem dar erro. Com marcas simples, o LaTeX passa intacto.
    """
    if re.search(r"^%%%\s*VAZIO\s*$", texto, flags=re.MULTILINE):
        return []
    partes = re.split(r"^%%%\s*(EXERCICIO|CONTINUACAO)\s*$", texto, flags=re.MULTILINE)
    resultado = []
    # partes = [antes_da_primeira_marca, marca1, corpo1, marca2, corpo2, ...]
    sobra = partes[0].strip()
    if sobra:  # modelo esqueceu a marca no início: trata como exercício novo
        resultado.append(("novo", sobra))
    for marca, corpo in zip(partes[1::2], partes[2::2]):
        corpo = corpo.strip()
        if corpo:
            resultado.append(("continuacao" if marca == "CONTINUACAO" else "novo", corpo))
    return resultado


def resolver_exercicio(cliente, provedor: str, modelo: str, enunciado: str) -> str:
    return limpar_resposta(chamar_modelo(cliente, provedor, modelo, None,
                                         PROMPT_RESOLUCAO + enunciado, max_tokens=8000))


def listar_modelos_gemini(cliente):
    print("Modelos do Gemini disponíveis para a sua chave:")
    for m in cliente.models.list():
        acoes = getattr(m, "supported_actions", None) or []
        if "generateContent" in acoes:
            print("  ", m.name.removeprefix("models/"))


# ---------------------------------------------------------------------------
# Saída
# ---------------------------------------------------------------------------


def escapar_texto(texto: str) -> str:
    trocas = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$",
              "#": r"\#", "_": r"\_", "{": r"\{", "}": r"\}"}
    return "".join(trocas.get(c, c) for c in texto)


def montar_documento(titulo: str, exercicios: list[str], resolucoes: list[str] | None) -> str:
    partes = [PREAMBULO, f"\\section*{{{escapar_texto(titulo)}}}\n"]
    for n, enunciado in enumerate(exercicios, start=1):
        partes.append(f"\n\\subsection*{{Exercício {n}}}\n{enunciado}\n")
        if resolucoes:
            partes.append(f"\n\\subsubsection*{{Resolução}}\n{resolucoes[n - 1]}\n")
    partes.append("\n\\end{document}\n")
    return "".join(partes)


def compilar_pdf(arquivo_tex: Path) -> bool:
    if not shutil.which("pdflatex"):
        print("  pdflatex não encontrado; o .tex foi gerado, compile no Overleaf ou no seu editor.")
        return False
    proc = subprocess.run(
        ["pdflatex", "-interaction=nonstopmode", "-halt-on-error", arquivo_tex.name],
        cwd=arquivo_tex.parent, capture_output=True, text=True,
    )
    if proc.returncode != 0:
        log = arquivo_tex.with_suffix(".log")
        print(f"  Erro ao compilar. Veja {log.name} (procure a linha que começa com '!').")
        return False
    for ext in (".aux", ".log", ".out"):
        arquivo_tex.with_suffix(ext).unlink(missing_ok=True)
    return True


def registrar_historico(arquivos, paginas, exercicios, incertos, segundos, modelo, resolveu):
    novo = not HISTORICO.exists()
    with HISTORICO.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if novo:
            w.writerow(["data", "arquivos", "paginas", "exercicios", "trechos_incertos",
                        "segundos", "com_resolucao", "modelo"])
        w.writerow([datetime.now().isoformat(timespec="seconds"), ";".join(a.name for a in arquivos),
                    paginas, exercicios, incertos, round(segundos, 1), resolveu, modelo])


# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------


def main():
    ap = argparse.ArgumentParser(description="Converte fotos/PDFs de listas de exercícios em LaTeX usando IA.")
    ap.add_argument("entradas", nargs="+", help="Imagens, PDFs ou pastas (na ordem das páginas).")
    ap.add_argument("-o", "--saida", help="Arquivo .tex de saída (padrão: nome do primeiro arquivo).")
    ap.add_argument("--titulo", default="Lista de Exercícios", help="Título do documento.")
    ap.add_argument("--resolver", action="store_true", help="Adiciona resolução comentada após cada exercício.")
    ap.add_argument("--pdf", action="store_true", help="Compila o PDF com pdflatex, se instalado.")
    ap.add_argument("--provedor", choices=["auto", "gemini", "claude"], default="auto",
                    help="IA usada (padrão: escolhe pela chave definida no terminal).")
    ap.add_argument("--modelo", help="Modelo da API (padrão: gemini-flash-latest ou claude-sonnet-5-5).")
    ap.add_argument("--listar-modelos", action="store_true", help="Lista os modelos do Gemini e sai.")
    args = ap.parse_args()

    provedor = escolher_provedor(args.provedor)
    modelo = args.modelo or os.environ.get("CONVERSOR_MODELO") or MODELOS_PADRAO[provedor]
    cliente = criar_cliente(provedor)

    if args.listar_modelos:
        if provedor != "gemini":
            sys.exit("--listar-modelos só funciona com o Gemini.")
        listar_modelos_gemini(cliente)
        return

    print(f"Usando {provedor} ({modelo}).")
    arquivos = coletar_arquivos(args.entradas)
    saida = Path(args.saida) if args.saida else arquivos[0].with_suffix(".tex")
    if saida.suffix.lower() != ".tex":
        saida = saida.with_suffix(".tex")

    inicio = time.perf_counter()

    # 1) Páginas
    paginas = []
    for arq in arquivos:
        paginas.extend(paginas_de(arq))
    print(f"{len(paginas)} página(s) para transcrever.")

    # 2) Transcrição página a página, juntando exercícios que continuam na página seguinte
    exercicios: list[str] = []
    for i, (dados, tipo, rotulo) in enumerate(paginas, start=1):
        print(f"  [{i}/{len(paginas)}] Lendo {rotulo}...")
        try:
            texto = transcrever_pagina(cliente, provedor, modelo, dados, tipo)
        except ErroIA as e:
            sys.exit(f"Erro ao ler {rotulo}: {e.args[1]}")
        blocos = separar_exercicios(texto)
        if not blocos:
            print("      (nenhum exercício nesta página)")
        for tipo_bloco, corpo in blocos:
            if tipo_bloco == "continuacao" and exercicios:
                exercicios[-1] += "\n\n" + corpo
            else:
                exercicios.append(corpo)

    if not exercicios:
        sys.exit("Nenhum exercício encontrado nas imagens.")
    print(f"{len(exercicios)} exercício(s) encontrados.")

    # 3) Resoluções (opcional)
    resolucoes = None
    if args.resolver:
        resolucoes = []
        for n, enunciado in enumerate(exercicios, start=1):
            print(f"  Resolvendo exercício {n}/{len(exercicios)}...")
            try:
                resolucoes.append(resolver_exercicio(cliente, provedor, modelo, enunciado))
            except ErroIA as e:
                print(f"      Falhou ({e.args[1]}); deixando sem resolução.")
                resolucoes.append(r"\textit{Resolução não gerada.}")

    # 4) Documento
    documento = montar_documento(args.titulo, exercicios, resolucoes)
    saida.write_text(documento, encoding="utf-8")
    segundos = time.perf_counter() - inicio

    incertos = documento.count(r"\incerto{")
    print(f"\nPronto: {saida}  ({segundos:.0f} s)")
    if incertos:
        print(f"Revise {incertos} trecho(s) marcado(s) com [?] em vermelho.")

    if args.pdf and compilar_pdf(saida):
        print(f"PDF: {saida.with_suffix('.pdf')}")

    registrar_historico(arquivos, len(paginas), len(exercicios), incertos, segundos,
                        f"{provedor}:{modelo}", args.resolver)


if __name__ == "__main__":
    main()
