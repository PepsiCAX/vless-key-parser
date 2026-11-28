# VLESS Key Parser

Python-утилита для извлечения и сортировки VLESS-ссылок из:

- обычного текстового файла;
- JSON-каталогов;
- удалённых URL;
- формата репозитория `tiagorrg/vless-checker`, включая поля `best`, `top10`, задержку и страны.

Скрипт сохраняет уникальные ключи в `output/all.txt` и создаёт отдельные TXT-файлы по странам в `output/countries/`.

## Запуск

```bash
python3 vless_parser.py --input keys.txt --output-dir output
python3 vless_parser.py --input docs/keys.json --output-dir output
python3 vless_parser.py --url https://raw.githubusercontent.com/tiagorrg/vless-checker/refs/heads/main/docs/keys.json --output-dir output
```

Для исходного репозитория:

```bash
python3 vless_parser.py \
  --url https://raw.githubusercontent.com/tiagorrg/vless-checker/refs/heads/main/docs/keys.json \
  --output-dir raw
```

## Формат результата

- `output/all.txt` — все уникальные найденные VLESS URI;
- `output/countries/*.txt` — ключи, сгруппированные по стране;
- `output/manifest.json` — название источника и количество ключей.

Ключи внутри JSON-групп сортируются по `latency_ms` от меньшего к большему. Без поля задержки ключи сохраняются после известных измерений.

## Требования

Только стандартная библиотека Python 3.10+; сторонние зависимости не нужны.
