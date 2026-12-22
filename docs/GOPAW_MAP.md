# GoPaw 地图数据核对

2026-12-22 读取 [GoPaw 地点清单](https://gopaw.io/api/venues)，只处理启用中的公园、商场和宠物美容店。数据已写入项目的 SQLite 库。运行时无需访问外部地图服务。

| 来源类别 | 原始记录 | 已关联记录 | 去重后关联的地点 | 待核实 |
| --- | ---: | ---: | ---: | ---: |
| 公园 | 83 | 74 | 69 | 9 |
| 商场 | 55 | 55 | 50 | 0 |
| 宠物美容 | 87 | 84 | 84 | 3 |

## 地点和坐标

- `map_sources` 保存原始 ID、原始名称与地址、经纬度、Google 地点 ID、来源链接和处理理由。还保留 9 条 DogDogHK 旧 ID 映射。查询 GoPaw 时请按 `source_name='GoPaw'` 过滤。没有可靠匹配的记录保留原始数据，`place_id` 为空，不推荐。
- 54 条美容记录通过 PetCircle 详情页和 GoPaw 的同一 Google 地点 ID 关联，另有 2 条通过品牌和具体铺位确认。商场使用名称、地址、分期和更名资料，例如[三布目更名 The ANGLE](https://www.hkej.com/property/article/id/4458656/)。只有楼宇相同不构成合并依据。旧 ID 仍可以跳转，地图和 Agent 共用主 ID。
- 54 条公园来源关联康文署场地。原有 60 个专用公园和 192 个共享公园各自保留。20 个额外的 GoPaw 地点标为 `community_park`，准入规则待核实。精确筛选两种官方类别时不包含社区记录。场地坐标不代表可带狗进入场内所有区域。
- `map_coordinates` 按主 ID 存放 WGS84 坐标、精度、地点或楼宇名、来源、复核日期和地点身份校验值。香港政府地图的 HK1980 方格坐标经 EPSG:2326 转 EPSG:4326。坐标主要来自 [香港政府地图](https://www.map.gov.hk/)、[香港政府地址查询服务](https://www.als.gov.hk/)、康文署、空间数据共享平台和 GoPaw。未逐店实地测量。建筑标记仅供寻找楼宇，不表示店门。没有可靠坐标的美容店只显示地址。
- 原始 `places` 保留来源记录，行数包含旧 ID，不能当作去重后总数。界面通过 `all_locations()` 读取合并结果。部分店铺只有楼宇定位，因此查看地图位置时请用 `map_coordinates` 或接口中的 `map_latitude` 和 `map_longitude`。旧表的地点经纬度不写入楼宇估算值。

## 复核

在仓库根目录执行以下命令。第二条可传入 GoPaw API 原始数组或项目抓取脚本的 venues 包装文件。脚本只读，列出未定位、暂缓发布、链接异常及快照差异。

```sh
.venv/bin/python -m pawplan.ingestion.audit_map
.venv/bin/python -m pawplan.ingestion.audit_map --snapshot data/raw/gopaw_venues.json
.venv/bin/python -m unittest tests.test_map_catalog
```

这是一次核对后的数据快照。后续更新时先比较新快照，再核对新增、搬迁和下线地点。常规 GoPaw 导入会跳过已经核对的 ID，康文署重导会保留社区记录。仅重跑旧采集脚本无法从空库重建本次人工匹配，请保留本版数据库。

```sql
SELECT s.source_id, json_extract(s.payload_json, '$.nameZh') AS name,
       s.decision, s.place_id, c.latitude, c.longitude, c.precision, c.source_url
FROM map_sources AS s
LEFT JOIN map_coordinates AS c ON s.place_id = c.place_id
WHERE s.source_name = 'GoPaw'
ORDER BY s.category, s.source_id;
```
