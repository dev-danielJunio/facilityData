# Preenchimento de Clientes por CNPJ — Interface Web Local

Aplicação web que roda no seu computador e abre automaticamente no navegador.
Não precisa de internet para a interface — apenas para consultar as APIs de CNPJ.

---

## Como usar

### Windows
Dê dois cliques em `iniciar.bat`

### Mac / Linux
```bash
chmod +x iniciar.sh
./iniciar.sh
```

### Manual (qualquer sistema)
```bash
pip install -r requirements.txt
python app.py        # ou python3 app.py no Mac/Linux
```

O navegador abre automaticamente em `http://localhost:5000`

---

## Como funciona

1. **Arraste ou selecione** sua planilha (`.xlsx`, `.xls` ou `.csv`)
2. A aplicação detecta automaticamente a coluna de CNPJ e mostra um resumo
3. Ajuste a **velocidade** (workers) — mais workers = mais rápido, mas mais chance de bloqueio pelas APIs
4. Clique em **"Preencher dados faltantes"**
5. Acompanhe o progresso em tempo real no log
6. Clique em **"Baixar planilha preenchida"** ao terminar

---

## Campos preenchidos automaticamente

| Coluna na planilha              | Dado buscado         |
|---------------------------------|----------------------|
| Nome / Razão Social             | Razão social         |
| Sobrenome / Nome Fantasia       | Nome fantasia        |
| Email                           | E-mail               |
| Endereço                        | Logradouro           |
| Número                          | Número               |
| Complemento (Sem virgulas)      | Complemento          |
| Bairro                          | Bairro               |
| CEP                             | CEP                  |
| Cidade                          | Município            |
| Estado                          | UF                   |
| Inscrição Estadual              | IE (se disponível)   |
| Entrega Logradouro/Bairro/CEP…  | Mesmo endereço       |

> Planilhas com nomes de coluna diferentes também funcionam —
> o sistema detecta automaticamente onde está o CNPJ.

---

## APIs utilizadas (gratuitas)

1. BrasilAPI — `brasilapi.com.br`
2. ReceitaWS — `receitaws.com.br`
3. CNPJA — `open.cnpja.com`

O sistema tenta as três em sequência e usa a primeira que responder.

---

## Dicas

- **Workers 3–5**: bom equilíbrio entre velocidade e estabilidade
- **Workers 1–2**: mais seguro para planilhas grandes (+500 linhas)
- Se o servidor retornar muitos erros, reduza os workers e tente novamente
- O servidor roda localmente — seus dados não saem do computador (exceto para as APIs de CNPJ)

---

## Estrutura dos arquivos

```
cnpj_app/
├── app.py           ← servidor Flask (backend)
├── templates/
│   └── index.html   ← interface web (frontend)
├── requirements.txt ← dependências Python
├── iniciar.bat      ← atalho Windows
├── iniciar.sh       ← atalho Mac/Linux
└── README.md
```
