# omdq — kiem tra description tren OpenMetadata

Mot column name chi duoc phep co **duy nhat mot dien giai**, du no nam o bao
nhieu bang khac nhau. `omdq` quet toan bo catalog, gom cac column theo ten,
so sanh mo ta cua chung, va chi ra cho nao dang mau thuan.

```
customer_id  (1.236 lan xuat hien, 3 cach dien giai)
   1.092 x  Ma dinh danh duy nhat cua khach hang.
      23 x  Ma khach hang trong he thong CRM cu.
      23 x  Khoa ngoai tro toi bang users.
   suggest: Ma dinh danh duy nhat cua khach hang.
```

Cong cu chay duoc tren catalog lon: da do thuc te **6.000.000 column trong
200.000 bang mat 128 giay, dinh bo nho 303 MB**. Du lieu duoc stream vao mot
file SQLite tam roi doc lai theo thu tu ten column, nen bo nho khong tang
theo so luong bang.

## Cai dat

```bash
git clone <repo> && cd omdq
pip install -e .
```

Chi can Python 3.9+, `requests` va `PyYAML`. Khong bat buoc thu vien nang nao.

## Chay nhanh

### 1. Tu file da export tu OpenMetadata

```bash
omdq scan -f export.json -o out/
```

`out/` se co `report.json`, `report.csv`, `report.md` va `report.html`.

### 2. Tu mcp.json

Neu ban da co san `mcp.json` tro toi OpenMetadata, dua thang file do vao:

```bash
omdq check-connection --mcp-config mcp.json
omdq scan --mcp-config mcp.json -o out/ --fix-csv fixes.csv
```

`omdq` doc host va JWT tu trong `mcp.json` — ca kieu stdio (bien moi truong
`OPENMETADATA_HOST_PORT` / `OPENMETADATA_JWT_TOKEN`) lan kieu HTTP (`url` +
header `Authorization`). Bien dang `${VAR}` va `${VAR:-mac_dinh}` deu duoc
thay the tu moi truong. Xem `examples/mcp.json`.

Mac dinh `omdq` lay thong tin ket noi tu `mcp.json` roi **quet qua REST API**
cua OpenMetadata, vi giao thuc MCP tra ve tung batch nho, khong hop de quet
hang trieu column. Muon ep dung giao thuc MCP thi them `--transport mcp`
(can `pip install 'omdq[mcp]'`).

### 3. Tu server truc tiep

```bash
omdq scan --host http://localhost:8585 --token "$OPENMETADATA_JWT_TOKEN" -o out/
```

## Ket qua tra ve

Moi column name duoc xep vao mot trong cac trang thai sau:

| Trang thai | Y nghia |
| --- | --- |
| `ok` | Moi noi deu dung mot cach dien giai |
| `missing_some` | Thong nhat mot cach dien giai, nhung vai bang de trong |
| `missing_all` | Khong bang nao mo ta column nay |
| `conflict_wording` | Nhieu cach viet nhung y nghia gan nhu nhau |
| `conflict_semantic` | Nhieu cach viet, y nghia thuc su khac nhau |
| `glossary_mismatch` | Khac voi cau chu da duyet trong glossary |
| `ignored` | Bi loai theo cau hinh, hoac xuat hien qua it de danh gia |

Diem quan trong: khac biet ve **dinh dang khong bi tinh la mau thuan**.
`Ma khach hang`, `**Ma khach hang**`, `<p>ma khach hang.</p>` va
`  MA KHACH HANG  ` deu duoc coi la mot. Chi khi noi dung thuc su khac nhau
thi moi bi bao loi.

### File `--fix-csv`

Day la file de sua nguoc lai vao OpenMetadata: moi dong la mot column cu the
o mot bang cu the can doi mo ta, kem cau chu de xuat.

```csv
status,table_fqn,column_path,column_name,data_type,current_description,suggested_description,suggestion_source
conflict_semantic,mysql.sales.dbo.orders,channel,channel,VARCHAR,Kenh cham soc khach hang,Kenh ban hang phat sinh giao dich,majority
```

## Cau hinh

```bash
omdq init-config omdq.yaml
omdq scan --mcp-config mcp.json -c omdq.yaml -o out/
```

Cac lua chon dang chu y (chi tiet trong `config/omdq.example.yaml`):

- **`matching.name_match`** — the nao la "cung mot column name".
  `case_insensitive` (mac dinh) coi `CustomerId` va `customerid` la mot;
  `canonical` coi ca `customer_id`, `customerId`, `Customer ID` la mot;
  `exact` thi phan biet tat ca.
- **`matching.desc_match`** — do chat khi so sanh mo ta. `loose` (mac dinh)
  bo qua hoa thuong, khoang trang, markdown, HTML va dau cau cuoi cau.
- **`matching.similarity_threshold`** — nguong tach `conflict_wording` khoi
  `conflict_semantic`. Ha xuong de coi nhieu khac biet la chuyen chu nghia.
- **`scope`** — pham vi phai duy nhat: `global` (mac dinh), `service`,
  `database` hoac `schema`. Dat `database` neu moi database duoc phep co
  cach hieu rieng.
- **`min_occurrences`** — mac dinh `2`, tuc column chi xuat hien o mot bang
  thi khong danh gia. Dat `1` neu muon bat ca truong hop do.
- **`ignore.columns`** — cac ten chung chung nhu `id`, `name`, `status` von
  di co nghia khac nhau tuy bang.
- **`glossary`** — cau chu da duyet. Column name nao co trong glossary thi
  bat buoc dung dung cau do, ke ca khi moi bang deu thong nhat mot cach viet
  khac. Xem `examples/glossary.example.yaml`.

## Dinh dang file dau vao

`omdq` tu nhan dien, khong can khai bao:

- Mang JSON cac table entity
- Envelope kieu REST: `{"data": [...], "paging": {...}}`
- JSON Lines, moi dong mot entity
- Ket qua Elasticsearch: `{"hits": {"hits": [{"_source": ...}]}}`
- CSV/TSV, ca kieu mot dong mot column lan kieu `column.*` cua OpenMetadata
- File `.gz` cua bat ky dang nao o tren

Column long nhau trong STRUCT duoc trai phang, va **lay ten la** de so sanh —
`address.city` duoc doi chieu voi moi column ten `city` khac.

Neu header CSV la tieng Viet hoac dat ten la, chi ro bang `--map`:

```bash
omdq scan -f bang.csv --map column=Ten_truong --map description=Dien_giai
```

## Dung trong CI

`omdq` tra ve `0` khi sach, `1` khi co vi pham, `2` khi khong chay duoc.

```bash
omdq scan --mcp-config mcp.json -c omdq.yaml -o out/ --fail-on conflict_semantic
```

`--fail-on` quyet dinh trang thai nao lam do build. Vi du chi chan
`conflict_semantic` truoc, roi siet dan sang `conflict_wording` va
`missing_all` khi catalog da sach hon.

Xem `.github/workflows/description-check.yml`.

## Quet catalog lon

Ket qua do tren mot may thuong, du lieu sinh bang `omdq sample`:

| Quy mo | Thoi gian | Bo nho dinh |
| --- | ---: | ---: |
| 24.000 column / 2.000 bang | 0,3 s | 34 MB |
| 6.000.000 column / 200.000 bang | 128 s | 303 MB |

Lan do 6 trieu column doc mot file JSON Lines 1,35 GB va ghi ra ca bon dinh
dang bao cao kem `--fix-csv`.

Bo nho gan nhu khong doi vi:

- File dau vao duoc **stream**, khong bao gio nap ca file vao RAM.
- Column duoc ghi thang xuong mot **SQLite tam** theo lo 20.000 dong.
- Khi phan tich, du lieu duoc doc lai **theo thu tu ten column**, moi lan chi
  gom mot ten. Bo nho phu thuoc vao so **cach dien giai khac nhau cua mot
  ten**, khong phu thuoc so bang.
- SQLite duoc dat `temp_store = FILE` de phan sap xep tran ra dia thay vi RAM.

Cac tham so dieu chinh khi can:

```bash
omdq scan -f big.jsonl --cache-mb 512 --db /data/stage.db --keep-db
```

`--db` chon cho dat file tam (mac dinh nam trong thu muc tam he thong, xoa
sau khi chay). `--keep-db` giu lai de truy van them bang SQL.

## Sinh du lieu thu

```bash
omdq sample sample.jsonl --tables 200000 --columns-per-table 30 --extra-names 40000
omdq scan -f sample.jsonl -o out/
```

## Phat trien

```bash
pip install -e '.[dev]'
python -m pytest
```

## Cau truc

```
omdq/
  cli.py           lenh dong lenh, ma thoat
  config.py        rules file, cac trang thai, quy tac bo qua
  normalize.py     chuan hoa ten column va mo ta truoc khi so sanh
  similarity.py    do gan giong, de tach loi chu nghia khoi loi y nghia
  store.py         SQLite tam, doc lai theo nhom ten column
  analyzer.py      quy tac chinh: mot ten, mot dien giai
  mcp_config.py    doc host va token tu mcp.json
  sources/         file export, REST API, giao thuc MCP
  report/          json, csv, markdown, html, va ban in ra terminal
```
