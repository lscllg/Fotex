# Fotex

**Da foto da lista de exercícios para o LaTeX, com IA.**

Ferramenta em Python que transforma **fotos ou PDFs escaneados de listas de exercícios** em um documento **LaTeX** organizado, usando um modelo de IA com visão: **Gemini** (Google, com plano gratuito) ou **Claude** (Anthropic).

## O problema

Na graduação em Engenharia de Controle e Automação (IFSP Suzano), as listas de exercícios chegam como foto do quadro, folha impressa ou PDF escaneado. Para estudar com material organizado, eu digitava cada enunciado em LaTeX à mão, com fórmulas, unidades e itens a), b), c). Uma lista de 10 exercícios levava cerca de **[XX] minutos**.

## A solução

```
foto/PDF  ──►  correção de rotação e tamanho  ──►  IA lê a página  ──►  separação e numeração  ──►  .tex / .pdf
```

- Lê **várias fotos ou PDFs** de uma vez, na ordem certa (`foto2` vem antes de `foto10`).
- Numera tudo em sequência: **Exercício 1, Exercício 2, …**
- Junta exercícios que **começam numa página e terminam na seguinte**.
- Marca em **vermelho com [?]** os trechos que a IA não leu com certeza, para eu revisar.
- Troca circuitos e gráficos que não dá para transcrever por uma **caixa com a descrição** e os valores visíveis.
- Opcional: gera uma **resolução comentada** passo a passo depois de cada exercício (`--resolver`).
- Registra cada uso em `historico.csv` (páginas, exercícios, tempo), para medir o ganho.

![Exemplo de saída](exemplo-saida.png)

## Resultados

| | Antes (manual) | Com a ferramenta |
|---|---|---|
| Lista de 10 exercícios | [XX] min | [YY] min (incluindo revisão) |
| Trechos para corrigir | — | [N] em média por lista |

*(Números medidos com o `historico.csv` nas listas de [disciplinas].)*

## Decisões técnicas e problemas resolvidos

1. **Evitar fórmulas corrompidas em silêncio.** O caminho óbvio seria pedir os exercícios à IA em JSON. Só que em JSON `\frac`, `\theta` e `\beta` viram caracteres de controle (`\f`, `\t`, `\b`) e as fórmulas quebram sem nenhum erro. Por isso usei marcas de texto simples (`%%% EXERCICIO`), e o LaTeX chega intacto.
2. **Fotos do celular "deitadas".** O celular salva a rotação num metadado (EXIF) que a imagem crua ignora. Agora o script corrige a rotação antes de enviar.
3. **Exercício cortado entre páginas.** Cada página é lida separadamente, então um exercício dividido virava dois. A IA passou a marcar `%%% CONTINUACAO`, e o script junta com o anterior.
4. **Numeração bagunçada.** Cada lista numera de um jeito ("1)", "Questão 2", "Ex. 3"). A IA remove a numeração original e o script numera tudo em sequência.
5. **A IA "inventava" quando não conseguia ler.** Criei o comando `\incerto{...}`: em vez de chutar sem avisar, o trecho duvidoso aparece em vermelho.

## Como usar

**1. Instale as dependências** (Python 3.10+):

```bash
pip install -r requirements.txt
```

**2. Configure a chave da API.** A chave do Gemini é gratuita e é criada em aistudio.google.com, no botão "Get API key":

```powershell
# Windows (PowerShell)
$env:GEMINI_API_KEY = "sua-chave-aqui"
```
```bash
# Linux / macOS
export GEMINI_API_KEY="sua-chave-aqui"
```

Para usar o Claude, instale `pip install anthropic` e defina `ANTHROPIC_API_KEY` no lugar da chave do Gemini.

**3. Rode:**

```bash
# uma foto
python conversor.py lista.jpg

# uma pasta de fotos, com título, gerando também o PDF
python conversor.py fotos_lista3/ -o lista3.tex --titulo "Lista 3 - Circuitos" --pdf

# PDF escaneado, com resolução comentada
python conversor.py lista.pdf --resolver
```

Sem LaTeX instalado, é só abrir o `.tex` no [Overleaf](https://www.overleaf.com).

| Opção | O que faz |
|---|---|
| `-o arquivo.tex` | Nome do arquivo de saída |
| `--titulo "..."` | Título do documento |
| `--resolver` | Adiciona resolução comentada após cada exercício |
| `--pdf` | Compila o PDF com `pdflatex` |
| `--modelo` | Troca o modelo (padrão: `gemini-flash-latest` ou `claude-sonnet-5-5`) |
| `--listar-modelos` | Mostra os modelos do Gemini disponíveis para a sua chave |
| `--provedor` | Força `gemini` ou `claude` (padrão: escolhe pela chave definida) |

## Limitações

- Circuitos e gráficos não são redesenhados: viram uma caixa com a descrição.
- Letra muito apagada ou foto tremida gera mais trechos `[?]`.
- As resoluções geradas pela IA podem ter erros: servem para conferir, não para copiar.
- No plano gratuito do Gemini há limite de requisições por minuto e por dia; o script espera e tenta de novo sozinho quando bate no limite.

## Tecnologias

Python · API do Gemini (Google) e API do Claude (Anthropic), com visão · Pillow · PyMuPDF · LaTeX


## Autora

**Luísa Callegari**, estudante de Engenharia de Controle e Automação no IFSP Suzano · [LinkedIn](https://www.linkedin.com/in/lu%C3%ADsa-callegari)
