"""글로벌 메이플 영어 용어 → 한국 메이플 유저들이 쓰는 말. 줄을 추가하면 바로 적용됨.
대소문자를 구분하는 이름(보스·직업)은 NAMES, 구분 없는 용어는 TERMS 에 넣기."""

TERMS = {
    # 점검·공지
    "unscheduled maintenance": "긴급 점검", "emergency maintenance": "긴급 점검",
    "scheduled maintenance": "정기 점검", "scheduled minor patch": "정기 마이너 패치",
    "maintenance": "점검", "patch notes": "패치노트", "known issues": "알려진 오류", "hotfix": "핫픽스",
    "real money trading (RMT)": "현금거래(RMT)", "real money trading": "현금거래", "botting": "매크로",
    "drop rate": "드롭률", "EXP": "경험치", "mesos": "메소", "meso": "메소",
    # 캐시샵
    "cash shop": "캐시샵", "royal styles": "로얄 스타일", "royal style": "로얄 스타일",
    "damage skins": "데미지 스킨", "damage skin": "데미지 스킨", "maple points": "메이플포인트",
    "permanent outfit packages": "영구 코디 패키지", "outfit packages": "코디 패키지", "outfit": "코디",
    # 강화
    "star force": "스타포스", "bonus potential": "에디셔널 잠재능력", "potential": "잠재능력",
    "eternal rebirth flames": "영원한 환생의 불꽃", "eternal rebirth flame": "영원한 환생의 불꽃",
    "powerful rebirth flames": "강력한 환생의 불꽃", "powerful rebirth flame": "강력한 환생의 불꽃",
    "rebirth flames": "환생의 불꽃", "rebirth flame": "환생의 불꽃",
    "spell traces": "주문의 흔적", "spell trace": "주문의 흔적", "cubes": "큐브", "cube": "큐브",
    "final damage": "최종 데미지", "boss damage": "보스 데미지",
    # 성장
    "hexa matrix": "HEXA 매트릭스", "v matrix": "V 매트릭스", "sol erda fragments": "솔 에르다 조각",
    "sol erda fragment": "솔 에르다 조각", "sol erda": "솔 에르다", "origin skills": "오리진 스킬",
    "origin skill": "오리진 스킬", "mastery cores": "마스터리 코어", "mastery core": "마스터리 코어",
    "nodestones": "코어 젬스톤", "nodestone": "코어 젬스톤", "link skills": "링크 스킬", "link skill": "링크 스킬",
    "arcane symbols": "아케인심볼", "arcane symbol": "아케인심볼", "arcane river": "아케인리버",
    "sacred symbols": "어센틱심볼", "sacred symbol": "어센틱심볼", "sacred power": "어센틱포스",
    "hyper burning": "하이퍼 버닝", "tera burning": "테라 버닝", "mega burning": "메가 버닝",
    "sunny sunday": "썬데이 메이플", "mu lung dojo": "무릉도장", "monster park": "몬스터파크",
    "party quests": "파티 퀘스트", "party quest": "파티 퀘스트", "gm buff event": "GM 버프 이벤트",
    # 마을
    "henesys": "헤네시스", "ellinia": "엘리니아", "perion": "페리온", "kerning city": "커닝시티",
    "lith harbor": "리스항구", "sleepywood": "슬리피우드", "nautilus": "노틸러스", "orbis": "오르비스",
    "el nath": "엘나스", "ludibrium": "루디브리엄", "leafre": "리프레", "maple world": "메이플 월드",
}

NAMES = {
    "Legion": "유니온", "Heroic World": "히로익 월드", "Interactive World": "인터랙티브 월드",
    "Classic World": "클래식 월드", "Quanah World": "콰나 월드", "Windia": "윈디아", "Zenith": "제니스",
    # 보스
    "Lotus": "스우", "Damien": "데미안", "Lucid": "루시드", "Gloom": "더스크", "Darknell": "듄켈",
    "Verus Hilla": "진 힐라", "Chosen Seren": "선택받은 세렌", "Seren": "세렌", "Kalos": "칼로스",
    "Kaling": "카링", "Limbo": "림보", "Baldrix": "발드릭스", "Black Mage": "검은 마법사",
    "Guardian Angel Slime": "가디언 엔젤 슬라임", "Zakum": "자쿰", "Horntail": "혼테일",
    "Pink Bean": "핑크빈", "Cygnus": "시그너스", "Magnus": "매그너스", "Von Leon": "반 레온",
    "Arkarium": "아카이럼", "Papulatus": "파풀라투스", "Vellum": "벨룸", "Crimson Queen": "블러디 퀸",
    "Pierre": "피에르", "Von Bon": "반반", "Hard Will": "하드 윌", "Normal Will": "노멀 윌", "Easy Will": "이지 윌",
    # 직업
    "Night Lord": "나이트로드", "Shadower": "섀도어", "Bishop": "비숍", "Dark Knight": "다크나이트",
    "Bowmaster": "보우마스터", "Marksman": "신궁", "Pathfinder": "패스파인더", "Buccaneer": "바이퍼",
    "Corsair": "캡틴", "Cannoneer": "캐논슈터", "Dawn Warrior": "소울마스터", "Blaze Wizard": "플레임위자드",
    "Wind Archer": "윈드브레이커", "Night Walker": "나이트워커", "Thunder Breaker": "스트라이커",
    "Mihile": "미하일", "Demon Slayer": "데몬슬레이어", "Demon Avenger": "데몬어벤져",
    "Battle Mage": "배틀메이지", "Wild Hunter": "와일드헌터", "Xenon": "제논", "Mercedes": "메르세데스",
    "Angelic Buster": "엔젤릭버스터", "Cadena": "카데나", "Illium": "일리움", "Hoyoung": "호영", "Khali": "칼리",
}

# 보스 난이도: 'Hard Lotus' → '하드 스우'
for _boss in ("Lotus", "Damien", "Lucid", "Gloom", "Darknell", "Verus Hilla", "Seren", "Kalos", "Kaling",
              "Limbo", "Baldrix", "Black Mage", "Zakum", "Horntail", "Pink Bean", "Magnus", "Papulatus", "Vellum"):
    for _en, _ko in (("Easy", "이지"), ("Normal", "노멀"), ("Chaos", "카오스"), ("Hard", "하드"), ("Extreme", "익스트림")):
        NAMES[f"{_en} {_boss}"] = f"{_ko} {NAMES[_boss]}"
