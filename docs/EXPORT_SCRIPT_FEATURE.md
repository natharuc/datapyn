# Exportar a análise como script

`Ctrl+Shift+E` grava os blocos da aba em um arquivo que roda fora do DataPyn.

| Formato | Conteúdo |
| --- | --- |
| `.py` | Todos os blocos, na ordem. Cada bloco SQL vira um DataFrame com o nome do bloco |
| `.sql` | Só os blocos SQL, com o valor dos parâmetros no lugar deles |
| `.ipynb` | Análises sem blocos SQL. Mantém as células de texto e os metadados do notebook |

O arquivo nunca leva a conexão nem a senha. Um `.py` com blocos SQL lê o endereço do banco da variável de ambiente `DATAPYN_DATABASE_URL`, no formato do SQLAlchemy.

Um bloco SQL chamado `pedidos`, com o parâmetro `@ano`, e um bloco Python viram:

```python
# Exported from DataPyn
import pandas as pd
import numpy as np
import polars as pl
import datetime
from decimal import Decimal
from uuid import UUID
import os
from sqlalchemy import create_engine, text

# Set the database URL in the environment; credentials are never exported.
db_engine = create_engine(os.environ['DATAPYN_DATABASE_URL'])

# --- Block 1 ---
pedidos = pd.read_sql(text('SELECT cliente, valor FROM pedidos WHERE ano = :ano'), db_engine, params={'ano': '2025'})

# --- Block 2 ---
total = pedidos['valor'].sum()
print(f'Total: {total}')
```

Para rodar:

```powershell
$env:DATAPYN_DATABASE_URL = "sqlite:///C:/dados/loja.db"
python analise.py
```

O código fica em `export_script`, de `source/datapyn_runtime/data_tools.py`.
