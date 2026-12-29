# Importar arquivos de dados

Arraste o arquivo para a janela do DataPyn, use **Abrir arquivo** (`Ctrl+O`) ou o botão **Importar dados**, na área de resultados. Vários arquivos podem ser arrastados de uma vez.

| Arquivo | O que acontece |
| --- | --- |
| `.csv`, `.tsv`, `.json`, `.parquet`, `.xlsx`, `.xls` | Os dados entram na aba atual como DataFrame, aparecem em **Resultados** e um bloco Python com o código da importação é adicionado ao fim |
| `.sql`, `.py`, `.ipynb`, `.dpw` | Abrem em uma aba nova |

A variável recebe o nome do arquivo, em minúsculas e sem espaços nem símbolos: `Vendas 2024.csv` vira `vendas_2024`. Um nome que começa com número ganha o prefixo `df_`. Quando a aba já tem uma variável com esse nome, nada é substituído; use **Importar dados** para escolher outro nome ou permitir a substituição.

O separador do CSV é detectado. O botão **Importar dados** também deixa escolher separador, decimal e codificação.

O bloco criado para um CSV:

```python
vendas_2024 = pd.read_csv("C:/dados/vendas_2024.csv", sep=";", encoding="utf-8-sig", decimal=".")
vendas_2024
```

O código fica em `desktop/src/importCode.ts` e em `import_data`, de `source/datapyn_runtime/data_tools.py`.
