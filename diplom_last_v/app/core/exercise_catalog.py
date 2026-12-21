"""Exercise definitions and compatibility checks for the catalogue and additional exercises."""

import re

GOALS = {'glutes':'Развить ягодичные мышцы','back':'Укрепить мышцы спины','legs':'Развить мышцы ног',
         'flexibility':'Улучшить гибкость','whole_body':'Укрепить всё тело','muscle_gain':'Увеличить мышечную массу',
         'endurance':'Повысить выносливость','fat_loss':'Снизить долю жира','other':'Другая цель'}
LEVELS = {'beginner':'Начинающий','intermediate':'Есть регулярный опыт','advanced':'Опытный'}
PLACES = {'gym':'Тренажёрный зал','home':'Дома','outdoors':'На улице','pool':'Бассейн','other':'Другое место'}
ACTIVITIES = {'fitness':'Фитнес и силовая подготовка','running':'Бег','swimming':'Плавание','cycling':'Велоспорт','other':'Другое направление'}
EQUIPMENT = {'dumbbells':'Гантели','barbell':'Штанга','bench':'Устойчивая скамья','cables':'Блочные тренажёры',
             'machines':'Силовые тренажёры','bands':'Эластичная лента','bike':'Велосипед / велотренажёр',
             'treadmill':'Беговая дорожка','board':'Плавательная доска','pool':'Бассейн'}
EQUIPMENT.update({'kettlebell':'Гиря','pullup_bar':'Турник','suspension':'Петли для тренировок'})
MOVEMENTS = {'impact':'Прыжки и ударная нагрузка','knee_flexion':'Приседания и выпады',
             'overhead':'Жимы над головой','hip_hinge':'Наклоны с отягощением'}
EXCLUSION_TEXT_LENGTH = 800

GYM_EQUIPMENT = {'dumbbells','barbell','bench','cables','machines','bike','treadmill'}


def selected_places(profile):
    places = profile.get('places')
    if places is not None:
        return places
    place = profile.get('place')
    return [place] if place else []


def exercise_exclusions(profile):
    text = profile.get('excluded_exercises')
    if text is not None:
        return text
    return '\n'.join(
        MOVEMENTS[key] for key in profile.get('excluded_movements', []) if key in MOVEMENTS
    )


def equipment_from_text(text, *, unavailable=False):
    """Recognize common equipment without discarding the trainer's full description."""
    normalized=text.lower().replace('ё','е')
    aliases={'dumbbells':r'гантел\w*', 'barbell':r'штанг\w*|гриф\w*',
             'bench':r'скам\w*', 'cables':r'кроссовер\w*|блочн\w*\s+(?:тренажер\w*|рам\w*|станци\w*)|тягов\w*\s+блок\w*',
             'machines':r'силов\w*\s+тренажер\w*', 'bands':r'резин\w*|лент(?:а|ы|у|ой|е|ами|ах)?|эспандер\w*',
             'bike':r'велосипед\w*|велотренажер\w*', 'treadmill':r'бегов\w*\s+дорожк\w*',
             'board':r'плавательн\w*\s+доск\w*|доск\w*\s+для\s+плаван\w*', 'pool':r'бассейн\w*',
             'kettlebell':r'гиря|гири|гирю|гирь\w*', 'pullup_bar':r'турник\w*', 'suspension':r'trx|петл\w*'}
    found=[]
    for key,pattern in aliases.items():
        matches=list(re.finditer(r'\b(?:'+pattern+r')\b',normalized))
        absent=lambda match:bool(re.search(r'(?:без|нет|исключ\w*)\s+(?:\w+\s+){0,2}$',normalized[max(0,match.start()-35):match.start()])
                                 or re.match(r'\s*(?:нет|отсутств\w*)\b',normalized[match.end():]))
        if any(absent(match)==unavailable for match in matches):
            found.append(key)
    return found


# Match location labels in ordinary inventory text such as «Дома — … В зале — …».
PLACE_MARKER = re.compile(
    r"(?<!\w)(дома|(?:в\s+)?(?:тренаж[её]рном\s+)?зал(?:е)?|на\s+улице|(?:в\s+)?бассейн(?:е)?|другое место)"
    r"\s*[:—–-]\s*", re.IGNORECASE,
)


def location_label(text):
    text = text.casefold()
    if text == 'дома':
        return 'home'
    if 'зал' in text:
        return 'gym'
    if 'улице' in text:
        return 'outdoors'
    if 'бассейн' in text:
        return 'pool'
    return 'other'


def equipment_by_place(profile, *, include_custom=False):
    places = selected_places(profile)
    notes = profile.get('equipment_description', '')
    markers = list(PLACE_MARKER.finditer(notes))
    sections = {place: [] for place in places}
    common = notes[:markers[0].start()] if markers else notes
    for index, marker in enumerate(markers):
        place = location_label(marker[1])
        if place in sections:
            end = markers[index + 1].start() if index + 1 < len(markers) else len(notes)
            sections[place].append(notes[marker.end():end])

    available = {}
    for place, details in sections.items():
        text = ' '.join((common, *details))
        equipment = set(equipment_from_text(text)) if notes.strip() else set(profile.get('equipment', []))
        missing = set(equipment_from_text(text, unavailable=True))
        if place == 'gym' and not re.search(
            r'\b(?:только|лишь|без оборудования|оборудования нет)\b', text, re.IGNORECASE,
        ):
            equipment.update(GYM_EQUIPMENT)
        if re.search(r'\b(?:нет тренаж[её]ров|без тренаж[её]ров|тренаж[её]ров нет)\b', text, re.IGNORECASE):
            missing.update({'machines', 'cables', 'bike', 'treadmill'})
        if place == 'pool':
            equipment.add('pool')
        if include_custom:
            for entry in re.split(r'[,;\n.!]+', text):
                entry = normalize_exclusion(re.sub(r'^\s*(?:есть|только|доступны?)\s+', '', entry, flags=re.I)).strip()
                if re.search(r'\b(?:без|нет|только|отсутств\w*|недоступ\w*|кроме)\b', entry):
                    continue
                equipment.update(part for part in re.split(r'\s+и\s+', entry)
                                 if 2 <= len(part) <= 64 and not equipment_from_text(part))
        available[place] = equipment - missing
    return available


def available_equipment(profile):
    by_place = equipment_by_place(profile)
    return set().union(*by_place.values()) if by_place else set(profile.get('equipment', []))


def weekly_places(profile, notes):
    """Recognize unambiguous single-place requests and leave richer schedules to the model."""
    match = re.fullmatch(
        r"\s*(?:(?:на этой неделе\s+)?(?:все\s+)?(?:занятия|тренировки)\s+)?"
        r"(?:только\s+)?(дома|в\s+зале|в\s+тренаж[её]рном\s+зале|на\s+улице|в\s+бассейне)[.!]?\s*",
        notes or '', re.IGNORECASE,
    )
    places = selected_places(profile)
    if match:
        choice = location_label(match[1])
        return [choice] if choice in places else []
    return places


def exercise_places(exercise, by_place):
    return [
        place for place, equipment in by_place.items()
        if set(exercise['equipment']) <= equipment
        and (not requires_running_space(exercise) or place == 'outdoors' or 'treadmill' in equipment)
    ]


def item(key, name, mode, targets, technique, equipment=(), activity='fitness', tags=(), sides=1, tempo=3):
    return dict(id=key,name=name,mode=mode,targets=list(targets),technique=technique,equipment=list(equipment),
                activity=activity,tags=list(tags),sides=sides,seconds_per_rep=tempo)


CATALOG = [
 item('march','Ходьба на месте','time',('whole_body','endurance'), 'Шагайте в удобном темпе, постепенно добавляя работу рук.'),
 item('running_march','Марш с подъёмом коленей','time',('legs','endurance'),
      'Поочерёдно поднимайте колени на удобную высоту и мягко опускайте стопы. Плавно добавляйте темп, сохраняя ровное дыхание.',
      activity='running',tags=('knee_flexion',)),
 item('joint_warmup','Суставная подготовка','time',('whole_body','flexibility'), 'Плавно вращайте плечи и голеностопы, затем выполните неглубокие приседания без веса.',tags=('knee_flexion',)),
 item('shoulder_warmup','Разминка плеч и лопаток','time',('back','whole_body'), 'Круговые движения плечами и мягкое сведение лопаток, без рывков.'),
 item('glute_bridge','Ягодичный мост на полу','reps',('glutes','legs'), 'Лёжа, стопы на полу. Поднимайте таз усилием ягодиц, не переразгибая поясницу.'),
 item('hip_thrust','Ягодичный мост с гантелью у скамьи','reps',('glutes','legs','muscle_gain'), 'Лопатки на устойчивой скамье, гантель закреплена на тазу. Поднимайте таз до линии корпуса.',('dumbbells','bench')),
 item('db_rdl','Румынская тяга с гантелями','reps',('glutes','legs','back','muscle_gain'), 'Отводите таз назад, гантели вдоль ног; спина сохраняет нейтральное положение.',('dumbbells',),tags=('hip_hinge',)),
 item('box_squat','Приседание к скамье','reps',('legs','glutes','whole_body'), 'Отводите таз к устойчивой скамье, мягко коснитесь её и встаньте; колени по направлению стоп.',('bench',),tags=('knee_flexion',)),
 item('goblet_squat','Гоблет-присед с гантелью','reps',('legs','glutes','muscle_gain'), 'Держите гантель у груди, приседайте до контролируемой глубины, пятки на опоре.',('dumbbells',),tags=('knee_flexion',)),
 item('reverse_lunge','Выпад назад с опорой','reps',('legs','glutes'), 'С опорой рукой сделайте шаг назад, опускайтесь подконтрольно; выполните обе стороны.',('bench',),tags=('knee_flexion',),sides=2),
 item('cable_kickback','Отведение ноги назад в кроссовере','reps',('glutes','muscle_gain'), 'Удерживайте корпус, отводите ногу назад без прогиба в пояснице; обе стороны.',('cables',),sides=2),
 item('hip_abduction','Разведение ног в тренажёре','reps',('glutes','muscle_gain'), 'Разводите колени подконтрольно, без инерции; возвращайте вес плавно.',('machines',)),
 item('band_abduction','Отведение бедра с лентой','reps',('glutes','legs'), 'Лента над коленями. Отводите бедро без поворота таза; выполните обе стороны.',('bands',),sides=2),
 item('cable_row','Горизонтальная тяга блока','reps',('back','muscle_gain','whole_body'), 'Тяните рукоять к нижним рёбрам, сводя лопатки; корпус не раскачивайте.',('cables',)),
 item('band_row','Тяга эластичной ленты','reps',('back','whole_body'), 'Надёжно закрепите ленту. Тяните локти назад, не поднимайте плечи.',('bands',)),
 item('db_row','Тяга гантели с опорой','reps',('back','muscle_gain'), 'Одна рука на устойчивой скамье, тяните гантель к тазу без разворота корпуса; обе стороны.',('dumbbells','bench'),sides=2),
 item('lat_pulldown','Тяга верхнего блока к груди','reps',('back','muscle_gain'), 'Тяните рукоять перед собой к верхней части груди, без рывка и запрокидывания корпуса.',('cables',)),
 item('bird_dog','Птица-собака','reps',('back','whole_body'), 'На четвереньках вытяните противоположные руку и ногу; таз неподвижен. Выполните обе стороны.',sides=2,tempo=4),
 item('dead_bug','Поочерёдное опускание руки и ноги лёжа','reps',('whole_body','back','core'), 'Лёжа на спине, медленно опускайте противоположные руку и ногу, сохраняя контроль поясницы.',sides=2,tempo=4),
 item('forearm_plank','Планка на предплечьях','time',('core',), 'Опирайтесь на предплечья, держите корпус ровно и дышите свободно.'),
 item('side_lying_abduction','Отведение бедра лёжа на боку','reps',('glutes','legs'), 'Лягте на бок и плавно поднимайте верхнюю ногу, удерживая таз неподвижно.',sides=2),
 item('glute_prep','Динамическая подготовка таза и ягодиц','time',('glutes','legs'),
      'Мягко перенесите вес с ноги на ногу, затем сделайте несколько невысоких отведений бедра и лёгких разгибаний таза. Не задерживайтесь в крайних положениях.'),
 item('pilates_rib_breath','Дыхание в рёбра лёжа','time',('core',),
      'Лягте на спину, согните ноги. На вдохе почувствуйте движение рёбер в стороны, на выдохе мягко верните их. Не задерживайте дыхание.',activity='other'),
 item('pilates_pelvic_clock','Часы тазом лёжа','time',('core','flexibility'),
      'Лёжа с согнутыми ногами, на выдохе чуть наклоните таз, на вдохе вернитесь к середине. Добавьте небольшие переносы вправо и влево.',activity='other'),
 item('pilates_side_prep','Боковое дыхание и подготовка корпуса','time',('core','flexibility'),
      'Сидя на коврике, на вдохе плавно вытянитесь вверх, на выдохе слегка наклонитесь в сторону и вернитесь. Чередуйте стороны.',activity='other'),
 item('pilates_heel_slide','Скольжение пяткой лёжа с выдохом','reps',('core','legs'),
      'На выдохе плавно выдвиньте пятку по коврику, таз сохраняйте неподвижным. На вдохе верните ногу. Выполните обе стороны.',activity='other',sides=2,tempo=5),
 item('pilates_toe_taps','Касания носком пола из положения «стол»','reps',('core',),
      'Лёжа с согнутыми поднятыми ногами, на выдохе коснитесь коврика одним носком. На вдохе вернитесь. Сохраняйте устойчивое положение таза.',activity='other',sides=2,tempo=5),
 item('pilates_bridge','Плечевой мост в пилатесе','reps',('core','glutes'),
      'Лёжа с опорой на стопы, поднимите таз на выдохе. На вдохе удержите устойчивое положение, затем плавно опуститесь на выдохе.',activity='other',tempo=6),
 item('pilates_clam','Ракушка на боку','reps',('glutes','core'),
      'Лёжа на боку с согнутыми ногами, оставьте стопы вместе и на выдохе раскройте верхнее колено без переката таза. Смените сторону.',activity='other',sides=2,tempo=5),
 item('pilates_leg_circle','Небольшие круги ногой лёжа','reps',('core','legs'),
      'Лёжа на спине, описывайте небольшие круги поднятой ногой. Выдыхайте на рабочем участке, таз держите устойчиво. Выполните обе стороны.',activity='other',sides=2,tempo=5),
 item('pilates_hundred_prep','Подготовка к сотне со стопами на коврике','time',('core',),
      'Лёжа, оставьте обе стопы на полу. Сделайте небольшие движения руками рядом с корпусом, сохраняя плавный вдох и выдох и устойчивость таза.',activity='other'),
 item('pilates_release','Отдых лёжа с мягким выдохом','time',('core','flexibility'),
      'Лёжа с согнутыми ногами, расслабьте плечи. Вернитесь к спокойному дыханию и мягко удлиняйте выдох без усилия.',activity='other'),
 item('pilates_side_release','Мягкое раскрытие грудной клетки лёжа на боку','time',('core','flexibility'),
      'Лёжа на боку, оставьте колени вместе. На выдохе мягко откройте верхнюю руку, возвращаясь на вдохе. Затем смените сторону.',activity='other',sides=2),
 item('yoga_cat_cow','Кошка-корова','reps',('flexibility','back'),
      'На четвереньках на вдохе направьте грудь вперёд, на выдохе мягко округлите спину. Двигайтесь в комфортной амплитуде.',activity='other',tempo=7),
 item('yoga_mountain','Поза горы (тадасана)','time',('flexibility','legs'),
      'Распределите вес на обе стопы, вытянитесь макушкой вверх, расслабьте плечи. Сохраняйте ровное дыхание.',activity='other'),
 item('yoga_balance_prep','Подготовка опоры и равновесия стоя','time',('flexibility','legs'),
      'Плавно перенесите вес на одну стопу, коснитесь пола носком другой и вернитесь в центр. Чередуйте стороны, сохраняя ровное дыхание.',activity='other'),
 item('yoga_tree_wall','Поза дерева с опорой на стену (врикшасана)','time',('flexibility','legs'),
      'Коснитесь стены рукой. Поставьте стопу на голень или оставьте носок на полу, не давите стопой на колено. Выполните обе стороны.',activity='other',sides=2),
 item('yoga_warrior_2','Поза воина II (вирабхадрасана II)','time',('flexibility','legs'),
      'Сделайте широкий устойчивый шаг, согните переднее колено в направлении стопы, разведите руки. Дышите ровно и повторите на другую сторону.',activity='other',tags=('knee_flexion',),sides=2),
 item('yoga_low_lunge','Низкий выпад (анджанеясана)','time',('flexibility','legs'),
      'Поставьте заднее колено на коврик, держите корпус вертикально, руки можно оставить на переднем бедре. Смените сторону.',activity='other',tags=('knee_flexion',),sides=2),
 item('yoga_sphinx','Поза сфинкса','time',('flexibility','back'),
      'Лёжа на животе, поставьте предплечья на коврик и мягко направьте грудь вперёд. Оставайтесь в удобном положении и дышите ровно.',activity='other'),
 item('yoga_child','Поза ребёнка (баласана)','time',('flexibility','back'),
      'Из положения на четвереньках плавно отведите таз к пяткам в удобной амплитуде. Расслабьте плечи, продолжайте спокойно дышать.',activity='other'),
 item('yoga_savasana','Шавасана','time',('flexibility',),
      'Лёжа на спине, удобно расположите руки и ноги. Позвольте дыханию вернуться к привычному ритму и выходите из положения плавно.',activity='other'),
 item('yoga_rest','Расслабление лёжа с согнутыми ногами','time',('flexibility',),
      'Лягте на спину, стопы на коврике. Расслабьте плечи и живот, дышите естественно. Перевернитесь на бок перед подъёмом.',activity='other'),
 item('wall_pushup','Отжимания от стены','reps',('whole_body','muscle_gain'), 'Ладони на стене, корпус прямой; сгибайте локти и плавно отталкивайтесь.'),
 item('incline_pushup','Отжимания от высокой скамьи','reps',('whole_body','muscle_gain'), 'Устойчивая опора, корпус прямой, локти направлены назад и в стороны.',('bench',)),
 item('db_press','Жим гантелей лёжа','reps',('whole_body','muscle_gain'), 'На скамье, стопы на полу; опускайте гантели подконтрольно, поднимайте без рывка.',('dumbbells','bench')),
 item('db_floor_press','Жим гантелей лёжа на полу нейтральным хватом','reps',('whole_body','muscle_gain'),
      'Лягте на пол, ладони направьте друг к другу. Опускайте локти подконтрольно до опоры и поднимайте гантели без рывка.',('dumbbells',)),
 item('chest_supported_row','Тяга гантелей с опорой грудью','reps',('back','muscle_gain','whole_body'),
      'Грудь опирается на наклонную скамью. Тяните локти к корпусу без раскачивания и плавно опускайте гантели.',('dumbbells','bench')),
 item('seated_leg_curl','Сгибание ног сидя в тренажёре','reps',('legs','whole_body','muscle_gain'),
      'Отрегулируйте валик и спинку. Плавно сгибайте ноги и возвращайте их, сохраняя опору спиной.',('machines',)),
 item('leg_extension','Разгибание ног сидя в тренажёре','reps',('legs','whole_body','muscle_gain'),
      'Совместите ось тренажёра с коленом. Поднимайте и опускайте валик подконтрольно, не отрывая таз от сиденья.',('machines',),tags=('knee_flexion',)),
 item('chair_squat','Вставание со стула без отягощения','reps',('legs','glutes','whole_body'),
      'Используйте устойчивый стул. Встаньте без толчка руками и плавно сядьте обратно.',tags=('knee_flexion',)),
 item('heel_slide','Скольжение пяткой лёжа','reps',('core','whole_body'),
      'Лягте на спину и поочерёдно выпрямляйте ногу, скользя пяткой по полу и сохраняя положение таза.',sides=2),
 item('calf_raise','Подъёмы на носки с опорой','reps',('legs','whole_body'), 'Держитесь за устойчивую опору, поднимайтесь на носки и медленно опускайтесь.'),
 item('hip_flexor_stretch','Растяжка передней поверхности бедра в выпаде','time',('flexibility','legs'), 'В положении выпада с коленом на мягкой опоре слегка подайте таз вперёд, без прогиба и боли.',sides=2,tags=('knee_flexion',)),
 item('hamstring_stretch','Мягкое вытяжение задней поверхности бедра лёжа','time',('flexibility','legs'), 'Лёжа, поддерживайте бедро руками и мягко разгибайте колено до комфортного натяжения; обе стороны.',sides=2),
 item('glute_stretch','Растяжка ягодичных лёжа','time',('flexibility','glutes'), 'Лёжа, положите голеностоп на противоположное бедро и мягко подтяните его; обе стороны.',sides=2),
 item('chest_stretch','Растяжка грудных мышц у стены','time',('flexibility','back'), 'Предплечье на стене, плавно разверните корпус до мягкого натяжения; обе стороны.',sides=2),
 item('thoracic_rotation','Повороты грудного отдела лёжа на боку','reps',('flexibility','back'), 'Колени вместе, раскрывайте верхнюю руку и грудную клетку без рывка; обе стороны.',sides=2,tempo=4),
 item('easy_walk','Спокойная ходьба','time',('endurance','whole_body','fat_loss'), 'Идите в ровном разговорном темпе, постепенно снижая темп к завершению.',activity='running'),
 item('easy_run','Лёгкий бег','time',('endurance','fat_loss'), 'Ровный темп, при котором можно говорить фразами; сохраняйте расслабленные плечи.',activity='running',tags=('impact',)),
 item('cycling','Равномерное педалирование','time',('endurance','fat_loss'), 'Удобная посадка, ровное вращение на указанном усилии, без тяжёлых передач.',('bike',),activity='cycling'),
 item('crawl','Кроль в ровном темпе','distance',('endurance',), 'Сохраняйте ровный гребок и непрерывный выдох в воду; без задержки дыхания.',('pool',),activity='swimming'),
 item('kick_board','Работа ног кролем с доской','distance',('endurance',), 'Доска перед собой, короткие движения ног от бедра; дышите свободно, не прогибайте поясницу.',('pool','board'),activity='swimming'),
 item('long_crawl','Кроль с акцентом на вытяжение','distance',('endurance',), 'После входа руки мягко вытягивайтесь вперёд, гребите без паузы со скольжением; не задерживайте дыхание.',('pool',),activity='swimming'),
 item('easy_swim','Лёгкий кроль для разминки и завершения','distance',('endurance',), 'Плывите лёгким кролем с ровным выдохом и спокойным ритмом; без ускорения.',('pool',),activity='swimming'),
 item('relax','Спокойная ходьба и восстановление дыхания','time',('whole_body','flexibility'), 'Постепенно снижайте темп ходьбы, расслабьте плечи и восстановите обычное дыхание.'),
 item('kb_deadlift','Тяга гири с пола','reps',('glutes','legs','back','muscle_gain'), 'Гиря между стопами. Отведите таз назад и поднимитесь с нейтральной спиной; опускайте подконтрольно.',('kettlebell',),tags=('hip_hinge',)),
 item('kb_goblet_squat','Приседание с гирей у груди','reps',('legs','glutes','muscle_gain'), 'Держите гирю у груди, приседайте до контролируемой глубины, сохраняя опору на всю стопу.',('kettlebell',),tags=('knee_flexion',)),
 item('supported_pullup','Подтягивания с опорой ногами','reps',('back','muscle_gain'), 'Используйте надёжный турник доступной высоты. Помогайте ногами с устойчивой опоры, тяните локти вниз, без раскачивания.',('pullup_bar','bench'),tags=('overhead',)),
 item('suspension_row','Тяга корпуса на петлях','reps',('back','whole_body','muscle_gain'), 'Проверьте крепление петель. Корпус прямой, тяните грудь к рукоятям, локти назад. Угол наклона подберите по усилию.',('suspension',)),
 item('band_clamshell','Ракушка с мини-лентой','reps',('glutes','legs'), 'Лягте на бок, согнув колени. Стопы вместе. Поднимайте верхнее колено без разворота таза.',('bands',),sides=2),
 item('step_up','Зашагивание на платформу','reps',('legs','glutes','muscle_gain'), 'Поставьте всю стопу на устойчивую невысокую платформу. Поднимитесь, плавно разгибая опорную ногу, и спуститесь подконтрольно.',('bench',),tags=('knee_flexion',),sides=2),
 item('side_plank','Боковая планка','time',('core','whole_body'), 'Расположите локоть под плечом. Удерживайте таз на линии корпуса и дышите ровно.',sides=2),
 item('pushup','Отжимания от пола','reps',('whole_body','muscle_gain'), 'Держите корпус ровно. Сгибайте локти подконтрольно и отталкивайтесь ладонями без рывка.'),
 item('run_mobility','Динамическая разминка перед бегом','time',('legs', 'endurance'),
      'Чередуйте плавные перекаты с пятки на носок, подъёмы колена и контролируемые махи ногой у опоры. Начинайте с небольшой амплитуды.'),
 item('treadmill_easy','Ходьба на беговой дорожке','time',('legs', 'endurance'),
      'Держите удобный темп. На разминке постепенно увеличивайте темп, в заминке плавно снижайте его.',('treadmill',),activity='running'),
 item('treadmill_run','Бег на дорожке','time',('endurance',),
      'Начните с удобной скорости и сохраняйте ровный шаг. Регулируйте скорость по заданному усилию.',('treadmill',),activity='running',tags=('impact',)),
 item('easy_pedal','Лёгкое педалирование','time',('legs', 'endurance'),
      'Крутите педали с небольшим сопротивлением. На разминке плавно набирайте ритм, в заминке постепенно снижайте темп.',('bike',),activity='cycling'),
 item('lower_mobility','Подвижность таза и голеностопа','time',('legs', 'glutes'),
      'Поочерёдно переносите колено вперёд над стопой и выполняйте плавные отведения бедра у опоры. Сохраняйте контроль корпуса.'),
 item('hip_reset','Мягкая подвижность таза лёжа','time',('glutes', 'core', 'flexibility'),
      'Лягте на спину, согните ноги. Плавно опускайте колени поочерёдно в стороны в небольшой комфортной амплитуде.'),
 item('ankle_reset','Подвижность голеностопа после нагрузки','time',('legs', 'flexibility'),
      'Сидя поочерёдно тяните стопу к себе и от себя, затем выполните плавные круги стопами без усилия.'),
 item('upper_reset','Мягкая подвижность плеч и грудного отдела','time',('back', 'flexibility'),
      'Опустите плечи, выполните небольшие круги плечами и плавные повороты грудной клетки. Дышите ровно.'),
]
BY_ID = {entry['id']:entry for entry in CATALOG}


def requires_running_space(exercise):
    return exercise['activity'] == 'running' and 'impact' in exercise['tags']


def eligible(profile, exercises=CATALOG):
    equipment = set().union(*equipment_by_place(profile, include_custom=True).values()) if selected_places(profile) else available_equipment(profile)
    places = selected_places(profile)
    excluded = set(profile.get('excluded_movements', []))
    exclusions = exercise_exclusions(profile)
    exclusion_phrases = [
        normalize_exclusion(part) for part in re.split(r'[,;\n]+', exclusions) if part.strip()
    ]
    exclusion_phrases = [phrase for phrase in exclusion_phrases if phrase.strip()]
    excluded.update(
        key for key, label in MOVEMENTS.items()
        if any(normalize_exclusion(label) in phrase for phrase in exclusion_phrases)
    )
    activity = profile.get('activity', 'fitness')
    if activity == 'auto':
        activities = {'fitness', 'running', 'cycling', 'other'}
        if (profile.get('pace_seconds') or profile.get('swim_pace_seconds_100m')) and (
                profile.get('continuous_distance_m') or profile.get('swim_continuous_m')):
            activities.add('swimming')
    elif activity in ('fitness', 'other'):
        activities = {'fitness', 'running', 'cycling', 'other'}
    else:
        activities = {'fitness', activity}

    def excludes_name(exercise):
        name = normalize_exclusion(exercise['name'])
        return any(phrase in name or name in phrase for phrase in exclusion_phrases)

    return [
        exercise for exercise in exercises
        if exercise['activity'] in activities
        and set(exercise['equipment']) <= equipment
        and not excluded.intersection(exercise['tags'])
        and (not requires_running_space(exercise) or 'outdoors' in places or 'treadmill' in equipment)
        and not excludes_name(exercise)
    ]


def normalize_exclusion(text):
    # Keep whole words so a rule like “жим” doesn't also remove “отжимания”.
    words = re.findall(r'\w+', text.casefold().replace('ё', 'е'))
    return ' ' + ' '.join(words) + ' '
