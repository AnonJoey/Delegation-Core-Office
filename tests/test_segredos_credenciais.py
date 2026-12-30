"""Credenciais que a lista de `segredos/padroes.py` nao cobria (Azure, AWS, Stripe e atribuicao
generica) e o outro lado: texto e codigo comuns em que o nome do campo aparece e nada e coberto.

Toda amostra e montada por concatenacao: nenhuma e credencial de verdade, e nenhum arquivo do
repositorio fica com um texto que um scanner de segredo tome por uma.
"""

from __future__ import annotations

import pytest

from delegation_core.segredos import proteger, redigir

BASE64_88 = "q7Zp" + "Xk2LmN8vRt5YwB3cHd9JfGs1AeUoIi6OyTz0PlKjMhQx4WnVbCr+E/aSDFGHJKL" + "ZXCVBNM123456789qwe" + "=="
HEX_32 = "3f9a" + "1c0b7e2d4a6f8091b3c5d7e9" + "b2c4"
ENTRA = "abc" + "8Q~" + "dEfGhIjKlMnOpQrStUvWxYz0123456789_"
AWS_40 = "wJalr" + "XUtnFEMI/K7MDENG/bPxRfiCY" + "zzEXAMPLEK"
STRIPE = "sk_" + "live_" + "51Hx9ZaBcDeFgHiJkLmNoPqRsT"
STRIPE_RESTRITA = "rk_" + "live_" + "51Hx9ZaBcDeFgHiJkLmNoPqRsT"
SENHA_A = "Tr0ub4dor" + "&3x"
SENHA_B = "Xk9#mP2" + "$vL7q"
SENHA_C = "Zx8!kQ2@" + "wE5#rT"
TOKEN_A = "a1B2c3D4" + "e5F6g7H8i9J0"
TOKEN_UUID = "123e4567-e89b" + "-12d3-a456-" + "426614174000"
TOKEN_MINUSCULO = "k3x9q2m7" + "w1z8n4b6v5c0" + "j2h7g3f9d1s4"
TOKEN_HEX = "9f8e7d6c5b4a" + "3928f7e6d5c4b3a2" + "0f1e"

# tipo esperado, texto, segredo dentro do texto
COM_SEGREDO = [
    ("azure_storage", "DefaultEndpointsProtocol=https;AccountName=contadeteste;AccountKey=" + BASE64_88
     + ";EndpointSuffix=core.windows.net", BASE64_88),
    ("azure_storage", "Endpoint=sb://fila.servicebus.windows.net/;SharedAccessKeyName=Root;SharedAccessKey=" + BASE64_88, BASE64_88),
    ("azure_openai", "AZURE_OPENAI_API_KEY=" + HEX_32, HEX_32),
    ("azure_openai", 'export AZURE_OPENAI_KEY="' + HEX_32 + '"', HEX_32),
    ("azure_apim", "Ocp-Apim-Subscription-Key: " + HEX_32, HEX_32),
    ("azure_apim", 'headers = {"Ocp-Apim-Subscription-Key": "' + HEX_32 + '"}', HEX_32),
    ("entra", "o client secret novo e " + ENTRA + " ate marco", ENTRA),
    ("entra", "AZURE_CLIENT_SECRET=" + ENTRA, ENTRA),
    ("aws_secreto", "aws_secret_access_key = " + AWS_40, AWS_40),
    ("aws_secreto", 'AWS_SECRET_ACCESS_KEY="' + AWS_40 + '"', AWS_40),
    ("stripe", "cobranca com " + STRIPE + " hoje", STRIPE),
    ("stripe", "chave restrita " + STRIPE_RESTRITA, STRIPE_RESTRITA),
    ("stripe", "chave de teste " + STRIPE.replace("live", "test"), STRIPE.replace("live", "test")),
    ("stripe", "webhook wh" + "sec_" + TOKEN_MINUSCULO, TOKEN_MINUSCULO),
    ("cookie", "Cookie: theme=dark; sessionid=" + TOKEN_MINUSCULO + "; lang=pt", TOKEN_MINUSCULO),
    ("cookie", '{"Set-Cookie": "sid=' + TOKEN_UUID + '; Path=/; HttpOnly"}', TOKEN_UUID),
    ("atribuicao", '{"user": "app", "password": "' + SENHA_A + '"}', SENHA_A),
    ("atribuicao", "senha: " + SENHA_B, SENHA_B),
    ("atribuicao", "**Senha:** " + SENHA_C + " (trocar no primeiro acesso)", SENHA_C),
    ("atribuicao", "db:\n  user: app\n  password: '" + SENHA_A + "'\n  port: 5432", SENHA_A),
    ("atribuicao", "CLIENT_SECRET=" + TOKEN_A, TOKEN_A),
    ("atribuicao", "API_KEY=" + TOKEN_HEX, TOKEN_HEX),
    ("atribuicao", 'const cfg = { apiKey: "' + TOKEN_A + '" };', TOKEN_A),
    ("atribuicao", "secret: " + SENHA_C, SENHA_C),
    ("atribuicao", "DJANGO_SECRET_KEY = '" + TOKEN_A + "'", TOKEN_A),
    ("atribuicao", "https://site.example/login?user=app&senha=" + SENHA_A, SENHA_A),
    ("atribuicao", "client_secret: " + TOKEN_UUID, TOKEN_UUID),
    ("atribuicao", "X_API_KEY=" + TOKEN_MINUSCULO, TOKEN_MINUSCULO),
]

# Frases e trechos de codigo comuns, em portugues e ingles: o nome do campo aparece, nada e segredo.
SEM_SEGREDO = [
    "a senha: do wifi mudou ontem",
    "password: (ver cofre)",
    "secret: santa",
    "Esta nota fala sobre senhas: como escolher, onde guardar e quando trocar.",
    "The password: it must have at least 8 characters and one symbol.",
    "password = input()",
    "password = getpass.getpass('Senha: ')",
    'api_key = os.environ["OPENAI_API_KEY"]',
    'api_key = os.environ.get("AZURE_OPENAI_API_KEY", "")',
    "api_key=os.getenv('API_KEY')",
    "API_KEY=<sua-chave>",
    "api_key: xxx",
    "password: changeme",
    "password=None",
    '"password": null,',
    "secret: true",
    "senha: ********",
    "PASSWORD=${DB_PASSWORD}",
    "password: $DB_PASSWORD",
    'password: "{{ db_password }}"',
    "api_key: ${{ secrets.OPENAI_API_KEY }}",
    "password: str = Field(..., min_length=8)",
    "def login(user: str, password: Optional[str] = None) -> bool:",
    "password=self.password,",
    "api_key=settings.API_KEY_V2,",
    "password = hashlib.sha256(senha.encode()).hexdigest()",
    "if password == confirmacao_da_senha:",
    "secret:\n  secretName: postgres-credentials-v2",
    "secret: arn:aws:secretsmanager:us-east-1:123456789012:secret:prod/db",
    "senha: a-mesma-do-ano-passado",
    "password: ver-no-cofre-da-equipe",
    "API_KEY=your_api_key_here",
    "API_KEY=YOUR-API-KEY-HERE",
    "api_key=xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
    "client_secret: (pedir ao administrador do tenant)",
    "| campo | valor |\n| password | obrigatorio, minimo de 12 caracteres |",
    "The api_key parameter is required; the secret is optional.",
    "Qual e a senha? Ninguem lembra, esta no cofre.",
    'password = request.form["password"]',
    "passwd: files systemd",
    "secret_key: config/credentials/production.key",
    "A reuniao de AccountKey=nada a ver com isso",
    "Ocp-Apim-Subscription-Key: {subscription-key}",
    "aws_secret_access_key = <YOUR_SECRET_ACCESS_KEY>",
    "o modulo sk_live_mode fica desligado no teste",
    "f\"password={senha}\"",
    "client_secret: 00000000-0000-0000-0000-000000000000",
    "API_KEY=0123456789abcdef0123456789abcdef",
    "secret: MyVeryLongCamelCaseName2",
    "api_key: gpt-4o-mini-2024-07-18",
    "password: utf8mb4_unicode_ci",
    "Senha: Incorreta!",
    "Password: Required*",
    "apiKey: process.env.API_KEY_V2!,",
    "secret: process.env.JWT_SECRET!",
    "password: Promise<Uint8Array>;",
    "api_key: Option<String>,",
    "secret: Buffer|string1",
    "senha: Obrigatoria* (minimo de 8)",
]


@pytest.mark.parametrize("tipo,texto,segredo", COM_SEGREDO)
def test_cada_credencial_nova_e_coberta(tipo, texto, segredo):
    coberto, n = redigir(texto)
    assert n == {tipo: 1} and segredo not in coberto and f"[REDIGIDO:{tipo}" in coberto


@pytest.mark.parametrize("texto", SEM_SEGREDO)
def test_texto_e_codigo_comuns_nao_sao_tocados(texto):
    assert redigir(texto) == (texto, {})


def test_bateria_de_texto_comum_tem_pelo_menos_25_casos():
    assert len(SEM_SEGREDO) >= 25 and len(set(SEM_SEGREDO)) == len(SEM_SEGREDO)


def test_so_o_valor_e_coberto_e_o_resto_da_linha_fica():
    coberto, _ = redigir("db_user=app\ndb_password=" + SENHA_A + "\ndb_port=5432")
    assert coberto == "db_user=app\ndb_password=[REDIGIDO:atribuicao]\ndb_port=5432"
    coberto, _ = redigir('{"password": "' + SENHA_A + '", "host": "db.local"}')
    assert coberto == '{"password": "[REDIGIDO:atribuicao]", "host": "db.local"}'


def test_atribuicao_nao_deixa_pedaco_da_senha_na_marca():
    """Senha escrita por gente: nem os quatro ultimos caracteres ficam, por mais longa que seja."""
    longa = SENHA_A + SENHA_B + SENHA_C
    coberto, n = redigir("senha: " + longa)
    assert coberto == "senha: [REDIGIDO:atribuicao]" and n == {"atribuicao": 1}


def test_padrao_proprio_vale_antes_da_atribuicao_e_nao_conta_duas_vezes():
    """`api_key: sk-ant-...` e da regra do provedor; a atribuicao ve a marca e nao conta de novo."""
    chave = "sk-ant-api03-" + "a" * 40
    coberto, n = redigir("api_key: " + chave)
    assert n == {"anthropic": 1} and coberto == "api_key: [REDIGIDO:anthropic:aaaa]"


def test_redigir_de_novo_nao_muda_nada():
    for _tipo, texto, _segredo in COM_SEGREDO:
        uma, _ = redigir(texto)
        assert redigir(uma) == (uma, {}), texto


def test_limite_declarado_senha_fraca_sem_simbolo_passa():
    """O preco de nao tocar em identificador (`postgres-credentials-v2`, `ver-no-cofre`): senha de
    palavra e ano, sem simbolo, tem a mesma forma e fica. Quem mudar a regra muda este teste sabendo."""
    texto = "password: " + "Primavera" + "2019"
    assert redigir(texto) == (texto, {})


def test_proteger_desligado_nao_cobre_as_novas():
    from types import SimpleNamespace
    texto = "senha: " + SENHA_B
    assert proteger(SimpleNamespace(redigir_segredos=False, server_token=""), texto) == (texto, {})
    assert proteger(SimpleNamespace(redigir_segredos=True, server_token=""), texto)[1] == {"atribuicao": 1}
