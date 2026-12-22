# Module 3 · 查找附近的宠物服务

## 用沙田餐厅验收

在项目根目录运行 `.venv/bin/python -m pawplan.api.main`，打开 [Parkview 详情](http://127.0.0.1:8000/explore?ids=fehd_2297800585)。点击「找附近」可以直接选择类别和 1、3、5 公里半径。也可以点击 **Ask PawPlan** 后用文字提问。

| 操作 | 当前本地数据下的预期结果 |
| --- | --- |
| 问「这家餐厅附近有没有狗公园？」 | 以新城市广场一期为参考点，3 公里内没有已核实的专用狗公园。另列 6 个宠物共享公园，提醒牵绳及指定范围 |
| 点击 **Show Nearby on Map** | 原餐厅标为「中心」，公园按卡片顺序标为 1 至 6。点 1 可查看沙田公园指定位置，直线约 0.24 公里 |
| 经地图的聊天按钮返回，追问「那 1 公里呢？」 | 保持同一中心及类别，缩小至 2 个共享公园 |
| 继续问「那兽医诊所呢？」 | 保留 1 公里半径，切换到兽医诊所 |
| 问「附近 3 公里有没有宠物美容店？」 | 4 个有建筑坐标的候选，均标明按建筑估算 |
| 问「附近 3 公里有什么宠物友善餐厅？」 | 19 个候选，默认展示最近的 8 个，排除原餐厅。同一建筑内的分店不推断实际铺位距离 |
| 问「3 公里内只要专用狗公园」 | 没有合适记录时返回提示，保持用户指定的半径及类型 |

### 检索及地图

- `GET /api/locations/{place_id}/nearby?category=parks&radius_km=3&limit=8` 和 Agent 共用 `find_nearby`。类别支持 `parks`、`restaurants`、`vets`、`groomers`。若严格要求公园类型可指定 `pet_garden` 或 `inclusive_park`。公园支持草地、饮水设施和狗厕条件。默认 3 公里，接口接受大于 0 且不超过 100 公里。
- 保留原有 SQLite。先按类别和明确给出的地区筛选，默认允许跨区。按统一 ID 排除中心，使用 Haversine 公式计算参考点间直线距离，以未舍入距离筛选。返回 `distance_km`、`facility_summary`、`reason` 和位置精度。路线、用时、入口和高差不在计算范围内。
- `POST /api/chat` 的 `nearby` 记录中心、类别、半径与替代提示，`places` 仅包含候选。每条消息单独保存地图链接。地图通过 `/api/explore/map?center_id=…&ids=…` 重新按 ID 取点，中心不占候选编号。重叠图标以引线指向参考点，底层经纬度不变。
- 保留 Module 2 的单点地图和 **Get Directions**。Google 地图可另行查看交通路线，携宠乘搭规则须单独核实。

### 数据来源与限制

公园参考点来自香港康文署的[宠物共享公园空间数据](https://data.gov.hk/tc-data/dataset/hk-lcsd-facility-facility-ipfp/resource/49e6d0dc-fc9a-410e-8773-f7d54da19c85)。只采用地区、名称、地址规范化后唯一匹配的点。原始数据下载地址保存在 `data/knowledge/park_points.json` 的 `source`，下载 GeoJSON 后可用 `.venv/bin/python -m scripts.import_park_points 文件路径` 更新。当前匹配 156 个地点。另有 7 组原始公园坐标存在明显地区偏差或异地重合，已排除这些坐标值。公园类别与设施依据现有康文署名录，例如[沙田共享公园](https://www.lcsd.gov.hk/clpss/tc/webApp/Facility/Details.do?did=10&fcid=&ftid=165)和[沙田狗公园](https://www.lcsd.gov.hk/clpss/tc/webApp/Facility/Details.do?did=10&fcid=&ftid=47)。

部分商场、餐厅及美容店采用香港政府地址查询服务的建筑参考点。每项记录的来源链接、GeoAddress 和关联地点指纹见 `data/knowledge/map_landmarks.json`。名称、地区或地址变化会使旧关联失效。以上资料由共享地点层读取，未覆盖原 SQLite 数据。缺少有效位置的中心会提示重新选择，缺少坐标的候选不参与距离计算。返回数量代表当前可定位的名录记录，不能推断实际营业状态或全区覆盖情况。

## 自动化检查

```sh
.venv/bin/python -m unittest discover -s tests -p test_nearby.py
node tests/test_place_context.cjs
```
