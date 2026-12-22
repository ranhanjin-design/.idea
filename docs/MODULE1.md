# Module 1：统一地点与检索

## 检索示例与数据范围

在地图上选中新城市广场，点击“问 Agent”，输入“这间商场有什么宠物友善餐厅？”。请求中的 `selected_place_id` 指定商场，`tool_trace` 会先显示 `get_place`，再显示同一 ID 的 `mall_restaurants`。结果中的 `places` 包含选中的商场及可核对的食肆，可按 `category` 区分。回复列表中的分店 ID 可以切换到该分店。

- `data/knowledge/mall_restaurants.json` 记录项目内食环署 2026-11-01 UTC 名单快照中明确列出商场和铺位的 100 个不同牌照，覆盖 18 个商场。新城市广场共 14 条，其中 10 条另列为一期子集。围方 3 条、圆方 8 条。商场的宠物政策不能证明单家餐厅的准入规则。
- SQLite 通过 `json_each` 读取指定商场的牌照集合，再按牌照号关联现有餐厅表。商场和餐厅都要通过名称、地区及地址校验，还要检查许可状态、来源及核实日期。新增或变更的店铺应在核对名录后更新关系文件。不同地区的冲突记录（如又一城）暂不采纳。Citylink 可用来验证资料不足的回应。
- `district_corrections.json` 按原始记录身份校正 4 条地址与地区不符的目录记录。它们共用的可疑坐标标为 `suspect_coordinates`，不参与距离计算。原始表保留原值。
- 中英文、简繁体和全半角名称可用于查询。仅用“宠物”“动物”等通用词不会自动锁定分店。同名候选可通过完整地址或回复地点 ID 选择。
- “沙田哪儿能给狗修毛”“沙田哪里能带狗吃饭”“沙田有草地和狗厕的公园”等问题使用离线双语语料和潜在语义分析（LSA）。模型在内存中对 TF-IDF 矩阵做截断奇异值分解，比较问题与服务、设施向量。类别、地区和许可由 SQL 筛选，设施须有实际记录。相似度用于排序，不能证明某店提供特定医疗服务，也不能证明餐厅位于某商场。语料只覆盖五类地点及部分公园设施。
- 选中有坐标的地点后，可问“附近 1 公里有哪些兽医诊所”。默认半径为 3 公里，可指定 0 至 100 公里之间的正数。距离按 Haversine 公式计算，属于直线距离。缺坐标时说明限制。

## 实现

`pawplan/database/locations.py` 是读取现有 restaurants / parks / places 的共享地点查询层，不维护第二份地点数据。Map 的 catalog、browse、map，Agent 的 get_place / find_places 及旧搜索工具均使用这一身份定义。

- `place_id` 沿用来源记录 ID；跨表 ID 冲突直接报错，禁止悄悄指向另一地点。
- 中英文名及有来源支持的人工确认别名均可用于匹配，支持 Unicode 全半角、大小写、标点及空格归一化；精确名称优先于部分名称/地址匹配。支持类别、地区和 bbox 结构化筛选。
- 相同类别、地区、归一化名称和完整地址均匹配、且已有电话不冲突时才合并目录重复记录；无地址不合并，同名不同地址不合并。公园的宠物花园/共享公园分区保留独立记录；不同餐厅牌照不合并。
- 优先采用较高证据层级的记录，`source_ids` 保留来源 ID；旧 ID 仍可查询到统一记录。不会猜测没有证据的中英文译名对应关系。
- Agent 命中多个同名分店时返回候选 ID 和地址要求确认。没有商场内部餐厅关联数据时明确说明不足，不根据地址推断包含关系。
- `latitude/longitude` 只提供已有的地点坐标；缺失、不合法和已知地区中心值为 null。`coordinate_quality` 分别记录 missing / district_centroid / stored_location。stored_location 仅表示数据库存有坐标，不代表已人工验证。
- 地图专用 `map_latitude/map_longitude` 可显示确定性的地区中心近似标记，`precision=district_centroid`，页面明确提示。禁止把展示坐标用于附近距离计算或准确导航。

## API

- `GET /api/locations?q=Happy%20Mall&category=malls&district=Sha%20Tin`
- `GET /api/locations/{place_id}`：未知或不再可推荐的 ID 返回 404。
- 地理范围：`bbox=south,west,north,east`，缺少真实坐标的地点不参与范围筛选。非法范围返回 422。
- `GET /api/explore/map` 中地点的 place_id 与上述详情和 Agent get_place 完全一致。旧版 id、restaurant_id、park_id 保留兼容；前端关联应使用 place_id。

地图进入 Agent 时，URL 携带 `place_id`，聊天页面显示当前地点及 ID。每个会话独立保存所选地点，每轮向 `/api/chat` 发送 `selected_place_id`；新建会话不继承旧选择。取消选择后恢复普通搜索。后端每轮重新按 ID 检索，返回规范 `selected_place_id` 和 `get_place` 调用记录；无效 ID 返回 404，不回退到名称匹配。即使启用了模型，同样先进行 ID 检索。

- `GET /api/locations/mall_official_new_town_plaza/restaurants` 按商场 ID 查询归属。没有有效证据时返回 `insufficient_evidence`。
- `GET /api/locations?q=沙田修毛&semantic=true` 开启混合检索。默认保留普通名称查询。
- `GET /api/locations?category=vets&center_id=gopaw_vet_1892&radius_km=1` 查询给定中心附近的诊所。地图展示用的偏移坐标不参与查询。

## 验证和已知数据缺口

安装测试依赖：`python -m pip install -r requirements-dev.txt`。

`python -m unittest tests.test_locations tests.test_hybrid_retrieval -v` 包含跨五类地点的固定种子随机抽样（每类 2 个，共 10 个）、旧接口 ID/坐标一致性、别名、同名分店、重复记录、缺失坐标、bbox 和缺少商场内部餐厅关系等案例。

`python -m scripts.module1_check --output docs/module1_validation.json` 保存 10 个地点的 Map 与 `/api/chat` 按 ID 查询的实际字段对照及坐标质量统计；固定种子可复现。记录包含来源及核实日期，但通过只证明一致性，不证明现实中的地址/坐标准确。

当前原始数据中，1,003 条餐厅全部缺少坐标；252 条公园有 189 条等于地区中心、7 条缺失。这批真实坐标仍需从可靠地点来源补齐。当前修改不会伪造坐标，也未修改原始数据库。

修改前的两项测试失败仍需另外处理：餐厅坐标覆盖不足，以及菜系数据包含 gopaw 方法而测试只允许 osm/human_review。未放宽这些测试以取得全绿。

## 增加已确认的语言别名

启动时会创建 `location_aliases` 表。其 `entity_type + source_id` 把别名绑定到具体来源记录，不会把一个品牌别名应用到全部分店。`identity_key` 绑定当前名称、地区和地址；来源记录发生变更后旧别名失效，需重新核实。

确认另一语言名称确实属于该分店后，可以执行：

```bash
python -m scripts.add_location_alias --place-id SOURCE_ID --alias '已确认的另一名称' --source-url 'https://场地网站/对应分店'
```

该命令需要真实来源 ID 和支持该别名的来源链接。系统不会凭翻译猜测两个地点相同。去重只改变共享查询结果，保留原始记录和旧来源 ID。

前端数据流测试：`node tests/test_place_context.cjs`，执行真实页面脚本并模拟 DOM 和网络响应，验证地图跳转参数、连续追问、会话隔离、取消选择和无效 ID。该检查不是浏览器视觉验收。
