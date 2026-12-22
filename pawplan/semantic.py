"""Small offline bilingual LSA index for pet services and park facilities.

Each document pairs an activity with a catalogue concept. Project queries and
venue descriptions into the same low-rank TF-IDF space. Scores only rank
candidates; they never establish permission, identity or mall membership.
"""
from functools import lru_cache
import re
import unicodedata

import numpy as np
from opencc import OpenCC

_CONVERTER = OpenCC('t2s')


@lru_cache(maxsize=16384)
def fold(text: str) -> str:
    return _CONVERTER.convert(unicodedata.normalize('NFKC', text).casefold())


# Repeated themes across different descriptions link activities and venue types.
DOCUMENTS = {
    'groomers': (
        '宠物美容 洗澡 洗个澡 冲凉 洗护 洗剪吹 梳毛 grooming bathing bath wash shampoo',
        '宠物美容 美容店 剪毛 剪个毛 修毛 理毛 剃毛 修剪毛发 造型 grooming haircut trim fur clipping',
        '宠物美容 剪指甲 修甲 护理 毛发清洁 grooming nail trimming groomer groomers groomed',
    ),
    'vets': (
        '兽医 诊所 看病 生病 不舒服 看医生 医院 vet vets clinic sick doctor hospital',
        '兽医 诊所 看诊 就医 检查身体 体检 打针 打疫苗 打预防针 接种 veterinary vaccination checkup clinic',
        '兽医 动物医院 治疗 求医 看牙 牙科 急诊 veterinarian dental emergency treatment',
    ),
    'parks': (
        '公园 宠物花园 遛狗 遛弯 散步 放风 散心 dog park parks walk walking stroll',
        '公园 宠物活动空间 草坪 草地 奔跑 跑跑 跑步 跑一跑 玩耍 撒欢 放电 户外 park exercise outdoors run play',
        '公园 共享公园 狗公园 休憩 玩乐 游乐 pet garden inclusive park recreation',
    ),
    'restaurants': (
        '餐厅 餐馆 食肆 吃饭 吃东西 吃点东西 堂食 restaurant restaurants eat food dining',
        '餐厅 食肆 用餐 午餐 晚餐 早餐 吃饭 饭店 restaurant dine dinner lunch breakfast',
        '餐厅 饮茶 喝咖啡 下午茶 咖啡店 cafe coffee tea brunch eateries dining',
    ),
    'malls': (
        '商场 逛街 逛商店 购物 买东西 shopping mall malls shop shops',
        '商场 购物中心 逛街 商厦 选购 shopping plaza retail center centre',
        '商场 百货商店 购物 买衣服 逛一逛 shopping department stores mall',
    ),
    'latrine': (
        '狗厕 狗厕所 狗狗厕所 宠物厕所 dog toilet latrine',
        '狗厕 如厕 便溺 方便一下 排泄区 dog relief latrine',
    ),
    'water': (
        '饮水机 饮水器 饮水设施 饮水点 饮水处 drinking fountain dispenser',
        '饮水机 供水设施 饮水站 饮水处 water fountain refill',
    ),
    'grass': (
        '草坪 草地 草皮 绿地 lawn turf grass',
        '草坪 草地 草丛 草场 grassy lawn turf',
    ),
}
FACILITIES = {'latrine', 'water', 'grass'}


def _terms(text):
    tokens = set()
    for word in re.findall(r'[a-z]{3,}|[\u3400-\u9fff]+', fold(text)):
        if word.isascii():
            tokens.add(word)
        else:
            tokens.update(word[i:i+2] for i in range(len(word)-1))
    return tokens - {'dog', 'pet', 'the', 'for', 'and', 'with', 'can', 'where', 'dogs',
                     '宠物', '狗狗', '地方', '一下', '东西', '中心', '身体', '活动'}


@lru_cache(maxsize=1)
def _index():
    docs = [(label, _terms(text)) for label, group in DOCUMENTS.items() for text in group]
    vocab = sorted(set.union(*(terms for _, terms in docs)))
    matrix = np.array([[float(t in terms) for t in vocab] for _, terms in docs])
    idf = np.log((len(docs)+1) / (matrix.sum(axis=0)+1)) + 1
    matrix *= idf
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    _, _, vt = np.linalg.svd(matrix, full_matrices=False)
    projection = vt[:12].T
    vectors = matrix @ projection
    profiles = np.array([np.mean([v for v, (label, _) in zip(vectors, docs) if label == key], axis=0)
                         for key in DOCUMENTS])
    profiles /= np.linalg.norm(profiles, axis=1, keepdims=True)
    return dict(zip(vocab, idf[:, None]*projection)), profiles


def _embed(text):
    weights, _ = _index()
    vectors = [weights[t] for t in sorted(_terms(text)) if t in weights]
    if not vectors:
        return None
    query = np.sum(vectors, axis=0)
    norm = np.linalg.norm(query)
    return query / norm if norm >= 1e-8 else None


def concepts(text):
    query = _embed(text)
    if query is None:
        return {}
    _, profiles = _index()
    return {k: round(float(v), 4) for k, v in zip(DOCUMENTS, profiles @ query) if v >= .32}


@lru_cache(maxsize=32)
def _place_profile(category, features):
    _, profiles = _index()
    vector = sum(profiles[list(DOCUMENTS).index(k)] for k in (category, *features))
    return vector / np.linalg.norm(vector)


def semantic_ranker(text):
    query = _embed(text)

    def similarity(place):
        if query is None:
            return 0
        features = tuple(sorted(park_features(place))) if place['category'] == 'parks' else ()
        return round(float(_place_profile(place['category'], features) @ query), 4)

    return similarity


def semantic_intent(text):
    scores = concepts(text)
    facilities = {key for key in FACILITIES if scores.get(key, 0) >= .4}
    categories = sorted(((value, key) for key, value in scores.items() if key not in FACILITIES), reverse=True)
    if facilities:
        return 'parks', facilities
    if not categories or categories[0][0] < .45 or (len(categories) > 1 and categories[0][0]-categories[1][0] < .12):
        return None, set()
    return categories[0][1], set()


def park_features(place):
    data = place.get('facilities') or {}
    if not isinstance(data, dict):
        return set()
    text = fold(' '.join(str(data.get(k) or '') for k in
                         ('ancillary_zh', 'ancillary_en', 'facilities_zh', 'facilities_en')))
    features = set()
    if data.get('has_dog_latrine') is True:
        features.add('latrine')
    if re.search('饮水机|饮水器|drinking fountain|water dispenser', text):
        features.add('water')
    if re.search(r'草坪|草地|\bturf\b|\blawn\b|\bgrass\b', text):
        features.add('grass')
    return features
