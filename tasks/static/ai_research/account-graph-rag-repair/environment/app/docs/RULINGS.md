# Past rulings of the data team

When a record, a name or a dated fact could be read more than one way, the data team decided it, and every later case has been decided the same way. These are some of those decisions. Each case shows only the records that mattered to it, as they were at the time, with the ids they had; they are not records of today's export, though the teams and people are ours (dates are `YYYY-MM-DD`, times UTC). Each lists the records involved, what happened to them in order, and the ruling: which records are one customer and its key, or the answer the question has.

### R-01 · One number, written three ways

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-525577 | Pateley Doyle Optics Ltd | NI015993 |  | ne27 5gz | 2021-09-28 |
| CRM-941373 | PATELEY DOYLE OPTICS | ni 015993 |  |  | 2022-01-01 |
| CRM-927680 | PATELEY DOYLE OPTICS | NI 015 993 |  |  | 2024-12-02 |

Ruling: `CRM-525577`, `CRM-927680`, `CRM-941373` are one customer (key `CRM-525577`).

### R-02 · One number, written three ways

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-244332 | Redbourne Robotics Ltd | NI010397 |  | SR24 4XE | 2022-04-22 |
| CRM-554378 | REDBOURNE ROBOTICS | ni 010397 |  |  | 2025-03-31 |
| CRM-164814 | REDBOURNE ROBOTICS | NI 010 397 |  |  | 2025-06-01 |

Ruling: `CRM-164814`, `CRM-244332`, `CRM-554378` are one customer (key `CRM-244332`).

### R-03 · Same name and postcode, different numbers

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-467292 | Thornby Oduya Machining Limited | SC389049 |  | LS28 1FE | 2023-04-01 |
| CRM-627802 | THORNBY ODUYA MACHINING LIMITED | 07752863 |  | LS281FE | 2023-04-18 |

Ruling: `CRM-467292` is a customer on its own (key `CRM-467292`). `CRM-627802` is a customer on its own (key `CRM-627802`).

### R-04 · Same name and postcode, different numbers

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-402538 | Novak & Forsyth Limited | SC765643 |  | LN3 1LP | 2022-02-20 |
| CRM-417251 | NOVAK & FORSYTH LIMITED | 04875466 |  | LN31LP | 2024-02-06 |

Ruling: `CRM-402538` is a customer on its own (key `CRM-402538`). `CRM-417251` is a customer on its own (key `CRM-417251`).

### R-05 · A record with only a web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-223289 | Danebury Welding plc | 06170347 | https://www.daneburywelding.co.uk/ | TF2 5DL | 2024-11-26 |
| CRM-935360 | Usworth Hartley Filtration Ltd |  | daneburywelding.co.uk. |  | 2025-01-28 |

Ruling: `CRM-223289`, `CRM-935360` are one customer (key `CRM-223289`).

### R-06 · A record with only a web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-619471 | Doyle & Forsyth Ltd | 02574030 | https://www.doyleandforsyth.co.uk/ | SR28 3NP | 2022-10-22 |
| CRM-972397 | Kirkham Robotics Supplies Ltd |  | doyleandforsyth.co.uk |  | 2023-10-30 |

Ruling: `CRM-619471`, `CRM-972397` are one customer (key `CRM-619471`).

### R-07 · A web site two numbered companies use

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-780612 | Nunnington Textiles Ltd | 02798536 | nunningtontextiles.co.uk | DD8 2AG | 2021-02-16 |
| CRM-844287 | Lanark Logistics Group Ltd | 01510674 | www.nunningtontextiles.co.uk | BB3 8FW | 2023-04-19 |
| CRM-907274 | Fenwick Welding |  | https://nunningtontextiles.co.uk/#about |  | 2022-05-25 |

Ruling: `CRM-780612` is a customer on its own (key `CRM-780612`). `CRM-844287` is a customer on its own (key `CRM-844287`). `CRM-907274` is a customer on its own (key `CRM-907274`).

### R-08 · A web site two numbered companies use

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-526215 | Morpeth Hosiery Limited | 06162748 | morpethhosiery.co.uk | S28 3XA | 2021-04-16 |
| CRM-355676 | Kirkham Whitlock Fasteners plc | NI086387 | www.morpethhosiery.co.uk | GL21 7PQ | 2023-01-11 |
| CRM-982563 | Jarrow Storage |  | https://morpethhosiery.co.uk/#about |  | 2022-06-05 |

Ruling: `CRM-355676` is a customer on its own (key `CRM-355676`). `CRM-526215` is a customer on its own (key `CRM-526215`). `CRM-982563` is a customer on its own (key `CRM-982563`).

### R-09 · Records without numbers sharing a web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-206381 | Eriksen & Fenton plc |  | eriksenandfenton.co.uk | LN27 6AD | 2023-12-14 |
| CRM-687096 | Iverson & Lindqvist |  | https://www.eriksenandfenton.co.uk/contact |  | 2022-09-16 |

Ruling: `CRM-206381`, `CRM-687096` are one customer (key `CRM-687096`).

### R-10 · Records without numbers sharing a web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-504864 | Scargill Robotics Partners plc |  | scargillroboticspartners.co.uk | EX8 1BB | 2021-10-03 |
| CRM-945799 | Jarrow Quarrying |  | https://www.scargillroboticspartners.co.uk/contact |  | 2022-11-22 |

Ruling: `CRM-504864`, `CRM-945799` are one customer (key `CRM-504864`).

### R-11 · Name and postcode

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-852032 | Bampton Dairies Ltd | 04646060 |  | HG28 2NQ | 2023-10-15 |
| CRM-514913 | BAMPTON DAIRIES LIMITED |  |  | hg282nq | 2021-12-19 |
| CRM-918586 | Bampton Dairies |  |  | NG8 6QL | 2023-06-22 |

Ruling: `CRM-514913`, `CRM-852032` are one customer (key `CRM-514913`). `CRM-918586` is a customer on its own (key `CRM-918586`).

### R-12 · Name and postcode

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-855345 | Rothley Blakely Upholstery plc | SC151401 |  | HR13 5EA | 2022-07-10 |
| CRM-540378 | ROTHLEY BLAKELY UPHOLSTERY LIMITED |  |  | hr135ea | 2022-07-23 |
| CRM-246442 | Rothley Blakely Upholstery |  |  | WN18 8EL | 2022-06-17 |

Ruling: `CRM-246442` is a customer on its own (key `CRM-246442`). `CRM-540378`, `CRM-855345` are one customer (key `CRM-855345`).

### R-13 · A name at a business park two numbered companies share

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-694189 | Fenton & Barlow Limited | 07650873 |  | PH17 5HW | 2022-12-16 |
| CRM-183134 | Fenton & Barlow Limited | SC536119 |  | PH17 5HW | 2023-09-10 |
| CRM-335839 | Fenton & Barlow |  |  | PH175HW | 2021-02-16 |

Ruling: `CRM-183134` is a customer on its own (key `CRM-183134`). `CRM-335839` is a customer on its own (key `CRM-335839`). `CRM-694189` is a customer on its own (key `CRM-694189`).

### R-14 · A name at a business park two numbered companies share

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-106051 | Platt & Ulrich Limited | 06474179 |  | HG1 3JU | 2024-03-04 |
| CRM-366277 | Platt & Ulrich Limited | SC950096 |  | HG1 3JU | 2023-01-26 |
| CRM-998648 | Platt & Ulrich |  |  | HG13JU | 2024-06-19 |

Ruling: `CRM-106051` is a customer on its own (key `CRM-106051`). `CRM-366277` is a customer on its own (key `CRM-366277`). `CRM-998648` is a customer on its own (key `CRM-998648`).

### R-15 · Two records that reach their company only through each other

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-929214 | Denholm Veterinary Ltd | 03162774 |  | GL17 8SH | 2024-06-25 |
| CRM-545068 | Thornby Direct |  | denholmveterinaryold.co.uk |  | 2023-09-19 |
| CRM-323739 | Denholm Veterinary Ltd |  | www.denholmveterinaryold.co.uk | GL17 8SH | 2023-06-26 |

Ruling: `CRM-323739`, `CRM-545068`, `CRM-929214` are one customer (key `CRM-323739`).

### R-16 · Two records that reach their company only through each other

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-513670 | Holloway & Platt plc | 07254758 |  | HR13 7EU | 2022-12-26 |
| CRM-198461 | Lanark Direct |  | hollowayandplattold.co.uk |  | 2022-03-22 |
| CRM-954874 | Holloway & Platt plc |  | www.hollowayandplattold.co.uk | HR13 7EU | 2023-08-30 |

Ruling: `CRM-198461`, `CRM-513670`, `CRM-954874` are one customer (key `CRM-198461`).

### R-17 · An old shared web site on records typed like two numbered companies

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-323748 | Neville & Doyle plc | SC174911 |  | EH20 8XR | 2021-10-23 |
| CRM-427915 | Corbridge Quarrying plc | 04410208 |  | BB11 5PL | 2022-12-30 |
| CRM-875832 | Neville & Doyle plc |  | nevilleanddoylecorbridgequarryingshared.co.uk | EH20 8XR | 2021-02-10 |
| CRM-259886 | Corbridge Quarrying plc |  | https://nevilleanddoylecorbridgequarryingshared.co.uk | BB11 5PL | 2024-03-25 |

Ruling: `CRM-323748` is a customer on its own (key `CRM-323748`). `CRM-427915` is a customer on its own (key `CRM-427915`). `CRM-259886`, `CRM-875832` are one customer (key `CRM-875832`).

### R-18 · An old shared web site on records typed like two numbered companies

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-322821 | Belford Hartley Pharma plc | SC922710 |  | TF26 3UP | 2024-12-10 |
| CRM-713178 | Rothley Doyle Fasteners Limited | 04242102 |  | WS1 1XL | 2023-08-05 |
| CRM-274783 | Belford Hartley Pharma plc |  | belfordhartleypharmarothleydoylefastenersshared.co.uk | TF26 3UP | 2022-11-18 |
| CRM-728885 | Rothley Doyle Fasteners Limited |  | https://belfordhartleypharmarothleydoylefastenersshared.co.uk | WS1 1XL | 2023-01-22 |

Ruling: `CRM-274783`, `CRM-728885` are one customer (key `CRM-274783`). `CRM-322821` is a customer on its own (key `CRM-322821`). `CRM-713178` is a customer on its own (key `CRM-713178`).

### R-19 · A web site and a name pointing at different companies

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-220454 | Greenhead Upholstery plc | 01632249 | greenheadupholstery.co.uk | WN6 8YR | 2024-12-23 |
| CRM-814668 | Jarvis & Yeats Ltd | 07657709 |  | WN25 5AS | 2021-07-03 |
| CRM-252621 | Jarvis & Yeats Ltd |  | greenheadupholstery.co.uk | WN25 5AS | 2022-12-13 |

Ruling: `CRM-220454`, `CRM-252621` are one customer (key `CRM-252621`). `CRM-814668` is a customer on its own (key `CRM-814668`).

### R-20 · A web site and a name pointing at different companies

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-389972 | Sandoval & Gallagher plc | 03664350 | sandovalandgallagher.co.uk | WS17 5DU | 2025-01-02 |
| CRM-777845 | Wark Bearings Systems Limited | 05016362 |  | L1 5LU | 2025-05-15 |
| CRM-905626 | Wark Bearings Systems Limited |  | sandovalandgallagher.co.uk | L1 5LU | 2023-09-03 |

Ruling: `CRM-777845` is a customer on its own (key `CRM-777845`). `CRM-389972`, `CRM-905626` are one customer (key `CRM-905626`).

### R-21 · A merge joins every record of both customers

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-247833 | Hartley & Jessop Ltd | SC886672 |  | OL15 2YL | 2024-04-29 |
| CRM-611672 | Hartley & Jessop | SC886672 |  |  | 2022-11-26 |
| CRM-856486 | Dunmore Packaging Supplies Limited | 04372327 | dunmorepackagingsupplies.co.uk |  | 2025-05-23 |
| CRM-755504 | Masham Hartley Optics |  | dunmorepackagingsupplies.co.uk |  | 2024-12-22 |

Then, in this order: `CRM-856486` was merged into `CRM-247833`; `CRM-635912` was added.

Records added on the way:

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-635912 | Mercer & Eriksen |  | https://www.dunmorepackagingsupplies.co.uk/ |  | 2025-07-01 |

Ruling: `CRM-247833`, `CRM-611672`, `CRM-635912`, `CRM-755504` are one customer (key `CRM-611672`). `CRM-856486` stands for `CRM-247833`.

### R-22 · A merge joins every record of both customers

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-495162 | Usworth Joinery Limited | SC965022 |  | LS5 3QL | 2023-01-24 |
| CRM-148982 | Usworth Joinery | SC965022 |  |  | 2021-04-26 |
| CRM-707320 | Hexley Logistics Supplies plc | 06017671 | hexleylogisticssupplies.co.uk |  | 2024-08-03 |
| CRM-466527 | Dalton & Whitlock |  | hexleylogisticssupplies.co.uk |  | 2021-12-17 |

Then, in this order: `CRM-707320` was merged into `CRM-148982`; `CRM-542310` was added.

Records added on the way:

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-542310 | Egton Foods |  | https://www.hexleylogisticssupplies.co.uk/ |  | 2025-07-01 |

Ruling: `CRM-148982`, `CRM-466527`, `CRM-495162`, `CRM-542310` are one customer (key `CRM-148982`). `CRM-707320` stands for `CRM-148982`.

### R-23 · A merge and a shared web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-929451 | Wark Weighing Limited | 07525985 | warkweighing.co.uk |  | 2023-02-28 |
| CRM-129639 | Barlow & Moreau plc | 05855729 | warkweighing.co.uk |  | 2023-01-11 |
| CRM-399162 | BARLOW & MOREAU PLC | 05855729 | https://warkweighing.co.uk/ |  | 2023-10-10 |
| CRM-496278 | Eriksen & Moreau |  | www.warkweighing.co.uk |  | 2024-07-09 |

Then, in this order: `CRM-129639` was merged into `CRM-929451`.

Ruling: `CRM-399162`, `CRM-496278`, `CRM-929451` are one customer (key `CRM-929451`). `CRM-129639` stands for `CRM-929451`.

### R-24 · A merge and a shared web site

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-101600 | Corbridge Builders Ltd | 01698025 | corbridgebuilders.co.uk |  | 2023-12-17 |
| CRM-381619 | Whitlock & Sandoval plc | 09317910 | corbridgebuilders.co.uk |  | 2023-05-06 |
| CRM-420994 | WHITLOCK & SANDOVAL PLC | 09317910 | https://corbridgebuilders.co.uk/ |  | 2021-10-17 |
| CRM-674815 | Hexley Uniforms |  | www.corbridgebuilders.co.uk |  | 2021-02-09 |

Then, in this order: `CRM-381619` was merged into `CRM-101600`.

Ruling: `CRM-101600`, `CRM-420994`, `CRM-674815` are one customer (key `CRM-674815`). `CRM-381619` stands for `CRM-101600`.

### R-25 · The surviving record of a merge is deleted

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-207761 | Usworth Jessop Surveying plc | 04789012 |  |  | 2021-03-09 |
| CRM-380969 | Usworth Jessop Surveying | 04789012 |  | TR20 2AT | 2023-04-22 |
| CRM-732526 | Elsdon Surveying Supplies Ltd | SC263177 |  |  | 2023-04-20 |
| CRM-815690 | ELSDON SURVEYING SUPPLIES LTD | SC263177 |  |  | 2021-03-05 |

Then, in this order: `CRM-732526` was merged into `CRM-207761`; `CRM-207761` was deleted.

Ruling: `CRM-380969`, `CRM-815690` are one customer (key `CRM-815690`). `CRM-207761` names nothing. `CRM-732526` names nothing.

### R-26 · The surviving record of a merge is deleted

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-408703 | Pateley Fasteners plc | 03805747 |  |  | 2025-05-05 |
| CRM-972500 | Pateley Fasteners | 03805747 |  | TR22 4WX | 2021-12-26 |
| CRM-952826 | Coxwold Glazing Limited | SC115362 |  |  | 2023-05-07 |
| CRM-661236 | COXWOLD GLAZING LIMITED | SC115362 |  |  | 2025-06-24 |

Then, in this order: `CRM-952826` was merged into `CRM-408703`; `CRM-408703` was deleted.

Ruling: `CRM-661236`, `CRM-972500` are one customer (key `CRM-972500`). `CRM-408703` names nothing. `CRM-952826` names nothing.

### R-27 · A deleted record of a merge is put back

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-734973 | Otterburn Scaffolding Limited | 07190809 |  |  | 2021-03-17 |
| CRM-680556 | Otterburn Scaffolding | 07190809 |  | HR15 8UU | 2024-02-20 |
| CRM-777064 | Lanark Quarrying Limited | 04018369 |  |  | 2024-07-28 |
| CRM-933366 | LANARK QUARRYING LIMITED | 04018369 |  |  | 2025-06-24 |

Then, in this order: `CRM-777064` was merged into `CRM-734973`; `CRM-734973` was deleted; `CRM-734973` was put back.

Ruling: `CRM-680556`, `CRM-734973`, `CRM-933366` are one customer (key `CRM-734973`). `CRM-777064` stands for `CRM-734973`.

### R-28 · A deleted record of a merge is put back

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-747273 | Brackley Weighing Ltd | 04978535 |  |  | 2024-06-10 |
| CRM-498854 | Brackley Weighing | 04978535 |  | GL1 4FA | 2024-11-02 |
| CRM-316868 | Kendal Weighing Holdings Limited | 07458877 |  |  | 2022-06-02 |
| CRM-169805 | KENDAL WEIGHING HOLDINGS LIMITED | 07458877 |  |  | 2021-04-13 |

Then, in this order: `CRM-316868` was merged into `CRM-747273`; `CRM-747273` was deleted; `CRM-747273` was put back.

Ruling: `CRM-169805`, `CRM-498854`, `CRM-747273` are one customer (key `CRM-169805`). `CRM-316868` stands for `CRM-747273`.

### R-29 · A deletion splits a customer

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-820346 | Kielder Bearings Ltd | 05641470 | kielderbearings.co.uk | L18 9QJ | 2022-10-21 |
| CRM-124191 | Matfen Upholstery |  | kielderbearings.co.uk |  | 2025-06-04 |
| CRM-175439 | Kielder Bearings Ltd |  |  | L18 9QJ | 2023-10-25 |

Then, in this order: `CRM-820346` was deleted.

Ruling: `CRM-124191` is a customer on its own (key `CRM-124191`). `CRM-175439` is a customer on its own (key `CRM-175439`). `CRM-820346` names nothing.

### R-30 · A deletion splits a customer

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-662618 | Jarrow Logistics plc | 08618722 | jarrowlogistics.co.uk | IP19 8EP | 2021-04-13 |
| CRM-969744 | Fenton & Penhale |  | jarrowlogistics.co.uk |  | 2024-09-17 |
| CRM-527444 | Jarrow Logistics plc |  |  | IP19 8EP | 2021-01-19 |

Then, in this order: `CRM-662618` was deleted.

Ruling: `CRM-527444` is a customer on its own (key `CRM-527444`). `CRM-969744` is a customer on its own (key `CRM-969744`). `CRM-662618` names nothing.

### R-31 · A merge undone

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-288022 | Belford Logistics Holdings Limited | 06934881 |  |  | 2021-02-10 |
| CRM-663308 | Dunmore Machining plc | SC919272 |  | EX10 7RH | 2021-08-30 |
| CRM-300699 | Dunmore Machining |  |  | EX10 7RH | 2023-05-24 |

Then, in this order: `CRM-663308` was merged into `CRM-288022`; the merge of `CRM-663308` was undone.

Ruling: `CRM-288022` is a customer on its own (key `CRM-288022`). `CRM-300699`, `CRM-663308` are one customer (key `CRM-663308`).

### R-32 · A merge undone

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-793859 | Usworth Upholstery Partners plc | 07075478 |  |  | 2021-03-19 |
| CRM-457477 | Ormsby Optics Limited | 04598423 |  | OL10 1ZS | 2025-05-02 |
| CRM-624103 | Ormsby Optics |  |  | OL10 1ZS | 2022-12-31 |

Then, in this order: `CRM-457477` was merged into `CRM-793859`; `CRM-624103` was deleted; `CRM-624103` was put back; the merge of `CRM-457477` was undone.

Ruling: `CRM-457477`, `CRM-624103` are one customer (key `CRM-624103`). `CRM-793859` is a customer on its own (key `CRM-793859`).

### R-33 · A customer erased by its key

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-560154 | Matfen Pharma Systems plc | 01125129 |  |  | 2021-03-04 |
| CRM-664585 | Matfen Pharma Systems | 01125129 |  |  | 2023-05-06 |
| CRM-857384 | Dunmore Forsyth Seating | SC617450 |  |  | 2025-04-14 |

Then, in this order: the customer with key `CRM-560154` was erased.

Ruling: `CRM-857384` is a customer on its own (key `CRM-857384`).

### R-34 · An erasure sent with an old key

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-650172 | Doyle & Pryor plc | 04240364 |  |  | 2021-03-04 |
| CRM-924230 | Doyle & Pryor | 04240364 |  |  | 2023-05-06 |
| CRM-225953 | Pendle Dairies Group | 07070132 |  |  | 2021-08-19 |

Then, in this order: the customer with key `CRM-924230` was erased.

Ruling: `CRM-225953` is a customer on its own (key `CRM-225953`). `CRM-650172`, `CRM-924230` are one customer (key `CRM-650172`).

### R-35 · Two records created the same day

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-263319 | Acklam Dairies Industries Limited | 04413974 |  |  | 2023-06-22 |
| CRM-749561 | Acklam Dairies Industries | 04413974 |  |  | 2023-06-22 |
| CRM-676213 | ACKLAM DAIRIES INDUSTRIES | 04413974 |  |  | 2023-08-01 |

Ruling: `CRM-263319`, `CRM-676213`, `CRM-749561` are one customer (key `CRM-263319`).

### R-36 · The key after the oldest record is merged away

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-983916 | Hartley & Langford Ltd | 05784121 |  |  | 2020-02-03 |
| CRM-460730 | Hartley & Langford | 05784121 |  |  | 2022-08-09 |
| CRM-206079 | HARTLEY & LANGFORD LTD | 05784121 |  |  | 2022-08-09 |

Then, in this order: `CRM-983916` was merged into `CRM-460730`.

Ruling: `CRM-206079`, `CRM-460730` are one customer (key `CRM-206079`). `CRM-983916` stands for `CRM-460730`.

### R-37 · Legal forms

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-736916 | Ridsdale Gallagher Bakeries Limited | 07185195 |  | HR3 5HU | 2021-05-27 |
| CRM-469604 | Ridsdale Gallagher Bakeries LTD. |  |  | HR35HU | 2024-02-26 |
| CRM-741131 | Services Ltd |  |  | EX9 1UF | 2023-03-27 |
| CRM-440867 | Services |  |  | ex9 1uf | 2023-08-13 |

Ruling: `CRM-469604`, `CRM-736916` are one customer (key `CRM-736916`). `CRM-440867`, `CRM-741131` are one customer (key `CRM-741131`).

### R-38 · Legal forms

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-585613 | Scargill Foods Limited | 08389396 |  | EH4 5DL | 2025-06-30 |
| CRM-859391 | Scargill Foods LTD. |  |  | EH45DL | 2023-04-15 |
| CRM-921659 | Holdings Ltd |  |  | NP12 2UL | 2021-11-29 |
| CRM-926918 | Holdings |  |  | np12 2ul | 2021-06-05 |

Ruling: `CRM-585613`, `CRM-859391` are one customer (key `CRM-859391`). `CRM-921659`, `CRM-926918` are one customer (key `CRM-926918`).

### R-39 · A name two customers have

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-111530 | Tarset Builders Limited | 02273763 |  | CF27 7DX | 2021-02-09 |
| CRM-169548 | Tarset Builders Limited | 09812289 |  | TR1 4LN | 2023-07-12 |

Ruling:

- "Tarset Builders" on 2021-01-24: names no single customer, so no customer is named

### R-40 · A name two customers have

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-482245 | Thornby Orchards plc | 01308913 |  | HX8 8SX | 2021-04-16 |
| CRM-482298 | Thornby Orchards plc | 04276727 |  | EH2 1SQ | 2022-11-03 |

Ruling:

- "Thornby Orchards" on 2024-07-19: names no single customer, so no customer is named

### R-41 · The name of a merged-away record

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-280114 | Hexley Seating Limited | NI054595 |  |  | 2021-11-06 |
| CRM-353738 | Hexley Seating | NI054595 |  | BB12 7HA | 2025-04-16 |
| CRM-647753 | Tarset Fasteners Systems Limited | SC949243 |  |  | 2024-06-16 |

Then, in this order: `CRM-647753` was merged into `CRM-280114`.

Ruling:

- "Tarset Fasteners Systems" on 2025-08-01: names the customer with key `CRM-280114` (record: `CRM-280114`)
- `CRM-647753`: stands for `CRM-280114`

### R-42 · The name of a merged-away record, after the surviving record goes

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-158672 | Lanark Jessop Dairies Limited | 08985310 |  |  | 2024-04-01 |
| CRM-679226 | Lanark Jessop Dairies | 08985310 |  | SR3 2WR | 2025-03-14 |
| CRM-161168 | Kielder Builders Ltd | 01696818 |  |  | 2025-03-02 |

Then, in this order: `CRM-161168` was merged into `CRM-158672`; `CRM-158672` was deleted.

Ruling:

- "Kielder Builders" on 2025-08-01: names no single customer, so no customer is named
- `CRM-161168`: names nothing

### R-43 · A trading name from its day

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-167756 | Lealholm Bakeries Limited | 06383467 |  |  | 2023-10-07 |

crm/trading_names.csv

| record_id | crm_id | trading_name | since |
| --- | --- | --- | --- |
| TN-86120 | CRM-167756 | Harlow Online | 2024-10-20 |

Ruling:

- "Harlow Online" on 2024-10-19: names no single customer, so no customer is named
- "Harlow Online" on 2024-10-20: names the customer with key `CRM-167756` (record: `TN-86120`)

### R-44 · A trading name from its day

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-912944 | Morpeth Scaffolding Limited | NI080503 |  |  | 2024-11-08 |

crm/trading_names.csv

| record_id | crm_id | trading_name | since |
| --- | --- | --- | --- |
| TN-57142 | CRM-912944 | Masham Express | 2024-08-02 |

Ruling:

- "Masham Express" on 2024-08-01: names no single customer, so no customer is named
- "Masham Express" on 2024-08-02: names the customer with key `CRM-912944` (record: `TN-57142`)

### R-45 · A codename after its name moves to another customer

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-295380 | Kirkham Textiles Holdings Limited | 04018047 |  |  | 2021-02-02 |
| CRM-884538 | Whitlock & Eriksen plc | 01449363 |  |  | 2021-06-06 |

chat/CH-17838.txt

| line |
| --- |
| [2024-05-10 10:20] codebot: Bullfinch now refers to Kirkham Textiles Holdings Limited |

Then, in this order: the line in `chat/CH-17838.txt` reached us; `CRM-295380` was renamed Bampton Castillo Filtration Ltd; `CRM-884538` was renamed Kirkham Textiles Holdings Limited.

Ruling:

- "Bullfinch" on 2024-06-09: names the customer with key `CRM-295380` (record: `CH-17838`)
- "Kirkham Textiles Holdings Limited" on 2024-06-09: names the customer with key `CRM-884538` (record: `CRM-884538`)

### R-46 · A codename after its name moves to another customer

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-123560 | Pateley Textiles Partners plc | NI055979 |  |  | 2021-02-02 |
| CRM-687331 | Harlow Weighing Limited | 01132153 |  |  | 2021-06-06 |

chat/CH-80900.txt

| line |
| --- |
| [2024-07-18 10:20] codebot: Grosbeak now refers to Pateley Textiles Partners plc |

Then, in this order: the line in `chat/CH-80900.txt` reached us; `CRM-123560` was renamed Bampton Packaging Ltd; `CRM-687331` was renamed Pateley Textiles Partners plc.

Ruling:

- "Grosbeak" on 2024-08-17: names the customer with key `CRM-123560` (record: `CH-80900`)
- "Pateley Textiles Partners plc" on 2024-08-17: names the customer with key `CRM-687331` (record: `CRM-687331`)

### R-47 · A codename after its customer's record is deleted

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-500841 | Netley Welding plc | 03927392 |  |  | 2021-02-02 |
| CRM-283674 | Dalton & Barlow Ltd | 08323634 |  |  | 2021-06-06 |

chat/CH-31815.txt

| line |
| --- |
| [2024-11-15 10:20] codebot: Waxwing now refers to Netley Welding plc |

Then, in this order: the line in `chat/CH-31815.txt` reached us; `CRM-500841` was deleted.

Ruling:

- "Waxwing" on 2024-12-15: names no single customer, so no customer is named

### R-48 · A codename given when its name was shared

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-279264 | Wark Packaging Limited | 06077612 |  |  | 2021-02-02 |
| CRM-222491 | Wark Packaging Limited | NI020597 |  |  | 2021-06-06 |

chat/CH-55203.txt

| line |
| --- |
| [2024-06-05 10:20] codebot: Oriole now refers to Wark Packaging Limited |

Then, in this order: the line in `chat/CH-55203.txt` reached us.

Ruling:

- "Oriole" on 2024-07-05: names no single customer, so no customer is named

### R-49 · A codename given when its name was shared

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-413275 | Halden Robotics Group plc | NI076864 |  |  | 2021-02-02 |
| CRM-889172 | Halden Robotics Group plc | 02795816 |  |  | 2021-06-06 |

chat/CH-96653.txt

| line |
| --- |
| [2024-02-07 10:20] codebot: Bee-eater now refers to Halden Robotics Group plc |

Then, in this order: the line in `chat/CH-96653.txt` reached us.

Ruling:

- "Bee-eater" on 2024-03-08: names no single customer, so no customer is named

### R-50 · Two amendments effective the same day

contracts/contracts.csv

| contract_no | crm_id | start | end | sla_tier | monthly_fee | services |
| --- | --- | --- | --- | --- | --- | --- |
| MSA-2024-6847 |  | 2024-02-01 | 2025-01-31 | Bronze | 650.00 | SVC-100 |

contracts/amendments.csv

| amendment_no | contract_no | effective | change | value |
| --- | --- | --- | --- | --- |
| AMD-778850 | MSA-2024-6847 | 2024-06-01 | tier | Silver |
| AMD-772385 | MSA-2024-6847 | 2024-06-01 | tier | Gold |

Ruling:

- the tier of `MSA-2024-6847` on 2024-06-01: Silver (set by `AMD-778850`)

### R-51 · Two amendments effective the same day

contracts/contracts.csv

| contract_no | crm_id | start | end | sla_tier | monthly_fee | services |
| --- | --- | --- | --- | --- | --- | --- |
| MSA-2024-8484 |  | 2024-02-01 | 2025-01-31 | Bronze | 650.00 | SVC-100 |

contracts/amendments.csv

| amendment_no | contract_no | effective | change | value |
| --- | --- | --- | --- | --- |
| AMD-908296 | MSA-2024-8484 | 2024-06-01 | tier | Silver |
| AMD-399749 | MSA-2024-8484 | 2024-06-01 | tier | Gold |

Ruling:

- the tier of `MSA-2024-8484` on 2024-06-01: Silver (set by `AMD-908296`)

### R-52 · Two memos effective the same day

services/catalog.json (the service)

| service_id | name | owner_team | since |
| --- | --- | --- | --- |
| SVC-172 | Cloud Hosting | T150 | 2023-01-01 |

org/memos

| memo | text |
| --- | --- |
| MEMO-3262 | Memo: MEMO-3262 / Date: 2025-01-02 / Effective: 2025-01-02 /  / Cloud Hosting (SVC-172) moves from the Backup and Recovery team to the Directory Services team on 2 January 2025. |
| MEMO-4574 | Memo: MEMO-4574 / Date: 2025-01-02 / Effective: 2025-01-02 /  / Cloud Hosting (SVC-172) moves from the Backup and Recovery team to the Integration team on 2 January 2025. |

Ruling:

- the owner of `SVC-172` on 2025-01-02: `T135` (set by `MEMO-4574`)

### R-53 · Two memos effective the same day

services/catalog.json (the service)

| service_id | name | owner_team | since |
| --- | --- | --- | --- |
| SVC-133 | SD-WAN | T175 | 2023-01-01 |

org/memos

| memo | text |
| --- | --- |
| MEMO-2002 | Memo: MEMO-2002 / Date: 2024-04-14 / Effective: 2024-04-14 /  / SD-WAN (SVC-133) moves from the Security Operations team to the Cloud Operations team on 14 April 2024. |
| MEMO-8947 | Memo: MEMO-8947 / Date: 2024-04-14 / Effective: 2024-04-14 /  / SD-WAN (SVC-133) moves from the Security Operations team to the Licensing team on 14 April 2024. |

Ruling:

- the owner of `SVC-133` on 2024-04-14: `T162` (set by `MEMO-8947`)

### R-54 · Rota rows that overlap

org/rota.csv

| rota_id | team_id | employee_id | start | end |
| --- | --- | --- | --- | --- |
| ROTA-181733 | T150 | E15777 | 2025-05-28T18:00:00Z | 2025-05-29T00:00:00Z |
| ROTA-194992 | T150 | E82916 | 2025-05-28T12:00:00Z | 2025-05-29T12:00:00Z |
| ROTA-651455 | T150 | E84232 | 2025-05-26T09:00:00Z | 2025-06-02T09:00:00Z |

Ruling:

- on call for team `T150` at 2025-05-28T19:00:00Z: `E15777` (row `ROTA-181733`)

### R-55 · Rota rows that overlap, starting together

org/rota.csv

| rota_id | team_id | employee_id | start | end |
| --- | --- | --- | --- | --- |
| ROTA-368610 | T103 | E90363 | 2025-04-28T09:00:00Z | 2025-05-05T09:00:00Z |
| ROTA-397846 | T103 | E47888 | 2025-04-30T12:00:00Z | 2025-05-01T12:00:00Z |
| ROTA-769237 | T103 | E73480 | 2025-04-30T12:00:00Z | 2025-05-01T00:00:00Z |

Ruling:

- on call for team `T103` at 2025-04-30T19:00:00Z: `E73480` (row `ROTA-769237`)

### R-56 · One e-mail address on two contacts

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-900455 | Lealholm Eriksen Quarrying Limited | 06003386 |  |  | 2022-03-26 |
| CRM-736640 | Egton Hosiery Solutions Ltd | 01034246 |  |  | 2021-05-18 |

crm/contacts.csv

| contact_id | crm_id | name | email |
| --- | --- | --- | --- |
| CT-276485 | CRM-900455 | Mateo Holloway | accounts@lealholmeriksenquarrying.co.uk |
| CT-964726 | CRM-736640 | Felix Pryor | accounts@lealholmeriksenquarrying.co.uk |

Ruling:

- the customer of a ticket raised by ACCOUNTS@LEALHOLMERIKSENQUARRYING.CO.UK: the customer with key `CRM-900455` (contact `CT-276485`)

### R-57 · One e-mail address on two contacts

| crm_id | name | reg_no | website | postcode | created |
| --- | --- | --- | --- | --- | --- |
| CRM-546835 | Lealholm Uniforms Ltd | 02129570 |  |  | 2023-07-19 |
| CRM-518990 | Otterburn Textiles Limited | 03080808 |  |  | 2022-07-06 |

crm/contacts.csv

| contact_id | crm_id | name | email |
| --- | --- | --- | --- |
| CT-449129 | CRM-546835 | Lars Vickers | accounts@lealholmuniforms.co.uk |
| CT-699677 | CRM-518990 | Sofia Jessop | accounts@lealholmuniforms.co.uk |

Ruling:

- the customer of a ticket raised by ACCOUNTS@LEALHOLMUNIFORMS.CO.UK: the customer with key `CRM-546835` (contact `CT-449129`)
