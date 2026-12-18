from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

from app.core.exercise_catalog import (
    EXCLUSION_TEXT_LENGTH, GOALS, EQUIPMENT, MOVEMENTS, PLACES,
    equipment_from_text, available_equipment, selected_places,
)


PRIMARY_GOAL_LENGTH = 800
Place = Literal['gym', 'home', 'outdoors', 'pool', 'other']
BODY_CIRCUMFERENCES = {
    'chest_cm': 'Грудь',
    'waist_cm': 'Талия',
    'hips_cm': 'Бёдра',
    'upper_arm_cm': 'Плечо (верхняя часть руки)',
    'thigh_cm': 'Бедро (одна нога)',
    'calf_cm': 'Голень',
}
Circumference = Annotated[float, Field(ge=0.1, le=400, allow_inf_nan=False)]


def profile_goal_fields(athlete):
    """Display goals from older cards in the same two fields as new cards."""
    if not athlete:
        return '', ''
    profile = athlete.get('training_profile') or {}
    category = profile.get('primary_goal')
    primary = profile.get('primary_goal_text') or (
        GOALS[category] if category in GOALS and category != 'other' else athlete['goal']
    )
    goals = [primary, *(GOALS[key] for key in profile.get('secondary_goals', []) if key in GOALS)]
    goals.append(profile.get('additional_goals_text', ''))
    legacy_outcome = athlete['goal'] if athlete['goal'] != primary else ''
    outcome = profile.get('goal_outcome', legacy_outcome)
    return '\n'.join(filter(None, dict.fromkeys(goals))), outcome


class TrainingProfile(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    activity: Literal['auto','fitness','running','swimming','cycling','other'] = 'fitness'
    activity_description: str = Field(default='', max_length=160)
    primary_goal: str = Field(default='', max_length=40)
    primary_goal_text: str = Field(default='', max_length=PRIMARY_GOAL_LENGTH)
    goal_outcome: str = Field(default='', max_length=220)
    secondary_goals: list[str] = Field(default_factory=list, max_length=3)
    additional_goals_text: str = Field(default='', max_length=400)
    level: Literal['','beginner','intermediate','advanced'] = ''
    place: Place | Literal[''] = ''
    places: list[Place] | None = Field(default=None, max_length=len(PLACES))
    place_description: str = Field(default='', max_length=160)
    age: int | None = Field(default=None, ge=1, le=120)
    height_cm: int | None = Field(default=None, ge=40, le=260)
    weight_kg: float | None = Field(default=None, ge=4, le=700, allow_inf_nan=False)
    sex: Literal['', 'female', 'male'] = ''
    chest_cm: Circumference | None = None
    waist_cm: Circumference | None = None
    hips_cm: Circumference | None = None
    upper_arm_cm: Circumference | None = None
    thigh_cm: Circumference | None = None
    calf_cm: Circumference | None = None
    equipment: list[str] = Field(default_factory=list, max_length=20)
    equipment_description: str = Field(default='', max_length=800)
    limitations: str = Field(default='', max_length=800)
    excluded_movements: list[str] = Field(default_factory=list, max_length=4)
    excluded_exercises: str | None = Field(default=None, max_length=EXCLUSION_TEXT_LENGTH)
    preferences: str = Field(default='', max_length=800)
    baseline: str = Field(default='', max_length=800)
    pace_distance_m: int | None = Field(default=None, ge=1, le=100000)
    pace_seconds: int | None = Field(default=None, ge=1, le=86400)
    continuous_distance_m: int | None = Field(default=None, ge=1, le=100000)
    distance_step_m: int | None = Field(default=None, ge=1, le=1000)
    # Kept for previously saved profiles; the form uses the general metrics above.
    swim_pace_seconds_100m: int | None = Field(default=None, ge=60, le=600)
    swim_continuous_m: int | None = Field(default=None, ge=25, le=5000)
    pool_length_m: Literal[25,50] = 25

    @field_validator('age','height_cm','weight_kg','swim_pace_seconds_100m','swim_continuous_m','pace_distance_m',
                     'pace_seconds','continuous_distance_m','distance_step_m', *BODY_CIRCUMFERENCES,mode='before')
    @classmethod
    def empty_number(cls,value):
        return None if value=='' else value

    @field_validator('weight_kg', *BODY_CIRCUMFERENCES, mode='before')
    @classmethod
    def decimal_measurement(cls, value):
        return value.replace(',', '.') if isinstance(value, str) else value

    @field_validator('pool_length_m',mode='before')
    @classmethod
    def pool_number(cls,value):
        return int(value)

    @model_validator(mode='after')
    def valid_choices(self):
        if self.primary_goal and self.primary_goal not in GOALS:
            raise ValueError('Выберите основную цель из списка.')
        for values, choices in ((self.secondary_goals,GOALS),(self.equipment,EQUIPMENT),(self.excluded_movements,MOVEMENTS)):
            if len(set(values)) != len(values) or any(v not in choices for v in values):
                raise ValueError('Некорректный выбор в анкете.')
        if self.primary_goal in self.secondary_goals:
            raise ValueError('Основную цель не нужно повторять в дополнительных.')
        if self.places is not None:
            self.places = [place for place in PLACES if place in self.places]
        if self.primary_goal=='other' and not self.primary_goal_text:
            self.primary_goal_text=getattr(self,'goal','')
        if self.equipment_description:
            self.equipment=equipment_from_text(self.equipment_description)
        if bool(self.pace_distance_m)!=bool(self.pace_seconds):
            raise ValueError('Для расчёта темпа укажите и дистанцию, и время её прохождения.')
        if self.swim_pace_seconds_100m and not self.pace_seconds:
            self.pace_distance_m=100
            self.pace_seconds=self.swim_pace_seconds_100m
        if self.swim_continuous_m and not self.continuous_distance_m:
            self.continuous_distance_m=self.swim_continuous_m
        if self.activity=='swimming' and not self.distance_step_m:
            self.distance_step_m=self.pool_length_m
        return self

    def questions(self):
        fields = {'primary_goal':'Укажите основную цель спортсмена.',
                  'level':'Укажите уровень подготовки.',
                  'limitations':'Укажите ограничения; если их нет, напишите об этом явно.'}
        missing = {key:question for key,question in fields.items() if not getattr(self,key)}
        profile = self.model_dump()
        places = selected_places(profile)
        if not places:
            missing['place'] = 'Отметьте хотя бы одно место занятий.'
        if self.primary_goal=='other' and not self.primary_goal_text:
            missing['primary_goal_text']='Опишите свою основную цель.'
        if self.activity=='other' and not self.activity_description:
            missing['activity_description']='Укажите направление занятий своими словами.'
        if 'other' in places and not self.place_description:
            missing['place_description']='Опишите, где проходят занятия.'
        if self.activity == 'swimming':
            if 'pool' not in places:
                missing['place'] = 'Укажите место занятий и условия для работы с дистанцией.'
            if not self.pace_seconds or not self.continuous_distance_m:
                missing['distance_baseline'] = 'В исходных показателях укажите время на известную дистанцию и дистанцию без остановки. Это нужно для расчёта объёма и длительности отрезков.'
        if self.activity=='cycling' and 'bike' not in available_equipment(profile):
            missing['equipment']='Подтвердите доступный велосипед или велотренажёр.'
        if self.activity=='running' and 'outdoors' not in places and 'treadmill' not in available_equipment(profile):
            missing['equipment']='Для бега укажите уличную площадку или доступную беговую дорожку.'
        return missing
