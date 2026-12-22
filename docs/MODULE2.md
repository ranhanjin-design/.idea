# Module 2 双向交互与导航验收说明

## 在本地试用

在项目根目录运行 `.venv/bin/python -m pawplan.api.main`，浏览器打开 [PawPlan](http://127.0.0.1:8000/)。以下示例可以在本地模式下运行。页面样式、Leaflet 和底图依赖网络。

1. 在新会话输入 “Recommend three dog-friendly restaurants near Sha Tin Station.”，或「沙田站附近推荐三家宠物友善餐厅」。
2. 点击 **Show All on Map**。地图按卡片顺序给推荐地点编号，自动调整视野。当前数据可看到 Parkview、國穗軒和牛奶冰室。新增资料后顺序可能变化。
3. 点击标记 2，核对详情中的地址和地点 ID，点击 **Ask PawPlan**。点击「大型犬能进吗？」再点「营业时间」。两次回复都应对应同一家店，并附资料来源。获准带狗并不能证明大型犬一定能进入。
4. 在同一会话中找到第 1 张卡片，点击 **Show on Map**。只应看到该地点的详情，再点 **Ask PawPlan** 后，当前地点切换为第 1 家。原会话中的推荐仍然可查。
5. 点击「取消地点选择」或新建会话，验证下一次普通提问没有携带之前的地点。也可从 [地图](http://127.0.0.1:8000/explore) 直接选择任意地点开始第 3 步。

## 数据如何流动

- 地图详情跳转到 `/?place_id=…`。聊天页用 `GET /api/locations/{place_id}` 校验，消耗 URL 参数后按会话保存当前选择。切换页面时用当前标签页的 sessionStorage 暂存会话。清空浏览器会话、禁用存储或超出配额都可能导致历史丢失。
- 每次 `POST /api/chat` 发送 `selected_place_id`。无效选择返回 404。调试时对照地图详情、聊天页当前地点和响应中 `tool_trace[0].arguments.place_id`，三处应相同。
- 回复的 `places` 记录包含 `place_id`、名称、地址、类别、`reason`、`source_url`、原始地点坐标和地图展示坐标。页面排除作为提问对象的 `selected_place_id`，例如商场内餐厅列表不会把商场算作餐厅。各条消息分别保存卡片。分页只展示本页结果。
- 模型模式下只接受本轮工具返回且模型明确引用的 ID。模型若省略标注，未标注的地点不会产生卡片。自动化测试使用模拟的模型响应，本地示例走确定性检索。
- 推荐链接仅传 ID。可直接查看[三家店的地图](http://127.0.0.1:8000/explore?ids=fehd_2297800585,fehd_2297801047,fehd_2297810629)。地图通过 `GET /api/explore/map?ids=…` 按顺序批量解析，最多 80 个 ID，同一实体只显示一次。失效 ID 进入 `unresolved_ids`。点击「查看全部」恢复普通浏览。

## 坐标依据与限制

| precision | 说明 |
| --- | --- |
| stored_location | 通过基本检查的地点坐标，未逐店实地验证 |
| building | 根据牌照地址核对的建筑参考点，具体楼层和铺号以地址为准 |
| missing | 无可靠坐标，只列地址和可选的外部地址搜索链接 |
| district_centroid | 普通浏览时的分区示意，仅供发现地点。推荐地图和距离计算均排除该估算 |

当前车站餐厅查询支持沙田站，默认直线半径 1 公里，优先列出不同建筑中的食肆。此查询使用沙田区内有坐标依据的记录，不能据此判断其他商户是否存在。附近设施默认直线半径 3 公里，使用建筑作为起点时会明确标注。距离不代表步行路线。

建筑参考点来自香港政府地址查询服务。可查看[沙田站](https://www.als.gov.hk/lookup?q=%E6%B2%99%E7%94%B0%E7%AB%99&n=5)和[新城市广场交通说明](https://www.newtownplaza.com.hk/visit-us/)。每个参考点的来源、GeoAddress 和地点指纹保存在 `data/knowledge/map_landmarks.json`。餐厅准入依据来自项目现有的[食环署名单](https://www.fehd.gov.hk/tc_chi/licensing/dog_restaurants/dog_restaurants_list.html)快照。名称、地区或地址变更会让旧建筑关联失效。添加位置时要核对政府结果中的完整地址及 GeoAddress，不能直接取首条匹配。建筑参考点不会写回数据库中的店铺经纬度。

## 2.3 从地图或 Agent 获取路线

1. 打开 [Parkview 详情](http://127.0.0.1:8000/explore?ids=fehd_2297800585)，点击 **Get Directions**。输入「沙田站」并选择步行，点击面板中的 **Get Directions** 打开 Google 地图。
2. 在地点详情点击 **Ask PawPlan**，问 “How can I get there?”。确认目的地仍是 Parkview。出发地留空会让 Google 地图尝试使用当前位置，无法定位时可手动输入。
3. 问「我从沙田站出发，怎么去这家餐厅？」。检查起点已填沙田站，终点是新城市广场一期。商场内的具体位置请按卡片中的楼层和铺号查找。
4. 在 Agent 的推荐卡片中点击另一家店的 **Get Directions**。核对名称、地址和终点随该卡片切换。点击「使用当前位置」可清除预填起点。
5. 切换到公共交通，确认面板突出显示宠物乘搭提示。通用路线未核实携宠资格，出发前应向相关运营商确认。系统不推断宠物可以乘车。

### 技术实现

- 地图与推荐卡片使用 `GET /api/locations/{place_id}/directions`。Agent 问路时由 `directions_answer()` 解析起点和方式，在 `POST /api/chat` 的 `directions` 字段返回同样的目的地数据。无效地点返回 404。同名分店无法区分时先选分店。
- `pawplan/tools/directions.py` 根据共享 ID 对应的记录选择地点坐标、建筑参考点或分店名称与地址。禁止使用分区估算位置。无可用坐标和地址时不生成路线。地址匹配结果和建筑入口都需要用户核对。
- `static/directions.js` 与 `static/directions.css` 提供两个页面共用的导航面板。通过 [Google Maps Directions URLs](https://developers.google.com/maps/documentation/urls/get-started#directions-action) 打开路线，使用 `api=1`、`destination`、可选的 `origin` 和 `travelmode`。默认为步行，可选驾车与公共交通。PawPlan 的 ID 只在项目内使用，未当作 Google Place ID。无需额外 Google API 密钥。
- 导航面板中的手动输入在浏览器内组成链接，点击后交由 Google 地图处理。PawPlan 导航面板不读取 GPS。如果将起点写在聊天消息中，该消息会按正常聊天流程发送给 PawPlan，并保留在当前标签页的会话中。

## 自动化验收

在项目根目录执行以下命令。

```sh
.venv/bin/python -m unittest discover -s tests -p test_map_interaction.py
node tests/test_place_context.cjs
.venv/bin/python -m unittest discover -s tests -p test_directions.py
node tests/test_directions.cjs
```
