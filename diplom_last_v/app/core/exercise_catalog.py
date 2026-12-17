"""Small, explicit exercise vocabulary; prescriptions are individual, not catalogue defaults."""

GOALS = {'glutes':'Развить ягодичные мышцы','back':'Укрепить мышцы спины','legs':'Развить мышцы ног',
         'flexibility':'Улучшить гибкость','whole_body':'Укрепить всё тело','muscle_gain':'Увеличить мышечную массу',
         'endurance':'Повысить выносливость','fat_loss':'Снизить долю жира','other':'Другая цель'}
LEVELS = {'beginner':'Начинающий','intermediate':'Есть регулярный опыт','advanced':'Опытный'}
PLACES = {'gym':'Тренажёрный зал','home':'Дома','outdoors':'На улице','pool':'Бассейн'}
ACTIVITIES = {'fitness':'Фитнес и силовая подготовка','running':'Бег','swimming':'Плавание','cycling':'Велоспорт'}
EQUIPMENT = {'dumbbells':'Гантели','barbell':'Штанга','bench':'Устойчивая скамья','cables':'Блочные тренажёры',
             'machines':'Силовые тренажёры','bands':'Эластичная лента','bike':'Велосипед / велотренажёр',
             'treadmill':'Беговая дорожка','board':'Плавательная доска','pool':'Бассейн'}
MOVEMENTS = {'impact':'Прыжки и ударная нагрузка','knee_flexion':'Приседания и выпады',
             'overhead':'Жимы над головой','hip_hinge':'Наклоны с отягощением'}


def item(key, name, mode, targets, technique, equipment=(), activity='fitness', tags=(), sides=1, tempo=3):
    return dict(id=key,name=name,mode=mode,targets=list(targets),technique=technique,equipment=list(equipment),
                activity=activity,tags=list(tags),sides=sides,seconds_per_rep=tempo)


CATALOG = [
 item('march','Ходьба на месте','time',('whole_body','endurance'), 'Шагайте в удобном темпе, постепенно добавляя работу рук.'),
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
 item('dead_bug','Поочерёдное опускание руки и ноги лёжа','reps',('whole_body','back'), 'Лёжа на спине, медленно опускайте противоположные руку и ногу, сохраняя контроль поясницы.',sides=2,tempo=4),
 item('wall_pushup','Отжимания от стены','reps',('whole_body','muscle_gain'), 'Ладони на стене, корпус прямой; сгибайте локти и плавно отталкивайтесь.'),
 item('incline_pushup','Отжимания от высокой скамьи','reps',('whole_body','muscle_gain'), 'Устойчивая опора, корпус прямой, локти направлены назад и в стороны.',('bench',)),
 item('db_press','Жим гантелей лёжа','reps',('whole_body','muscle_gain'), 'На скамье, стопы на полу; опускайте гантели подконтрольно, поднимайте без рывка.',('dumbbells','bench')),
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
]
BY_ID = {entry['id']:entry for entry in CATALOG}


def eligible(profile):
    equipment = set(profile.get('equipment', [])) | ({'pool'} if profile.get('place') == 'pool' else set())
    excluded = set(profile.get('excluded_movements', []))
    activity = profile.get('activity', 'fitness')
    return [e for e in CATALOG if set(e['equipment']) <= equipment and not excluded.intersection(e['tags'])
            and not (e['id']=='easy_run' and profile.get('place')!='outdoors' and 'treadmill' not in equipment)
            and (e['activity'] in ('fitness', activity) or activity == 'fitness' and e['activity'] != 'swimming')]
