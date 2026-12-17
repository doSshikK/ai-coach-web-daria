from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator

from app.core.exercise_catalog import GOALS, EQUIPMENT, MOVEMENTS


class TrainingProfile(BaseModel):
    model_config = ConfigDict(extra='forbid')
    activity: Literal['fitness','running','swimming','cycling'] = 'fitness'
    primary_goal: str = Field(default='', max_length=40)
    secondary_goals: list[str] = Field(default_factory=list, max_length=3)
    level: Literal['','beginner','intermediate','advanced'] = ''
    place: Literal['','gym','home','outdoors','pool'] = ''
    equipment: list[str] = Field(default_factory=list, max_length=12)
    limitations: str = Field(default='', max_length=800)
    excluded_movements: list[str] = Field(default_factory=list, max_length=4)
    preferences: str = Field(default='', max_length=800)
    baseline: str = Field(default='', max_length=800)
    swim_pace_seconds_100m: int | None = Field(default=None, ge=60, le=600)
    swim_continuous_m: int | None = Field(default=None, ge=25, le=5000)
    pool_length_m: Literal[25,50] = 25

    @field_validator('swim_pace_seconds_100m','swim_continuous_m',mode='before')
    @classmethod
    def empty_number(cls,value):
        return None if value=='' else value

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
        return self

    def questions(self):
        fields = {'primary_goal':'Выберите основную цель и при необходимости дополнительные цели.',
                  'level':'Укажите уровень подготовки.', 'place':'Укажите место и доступное оборудование.',
                  'limitations':'Укажите ограничения; если их нет, напишите об этом явно.'}
        missing = {key:question for key,question in fields.items() if not getattr(self,key)}
        if self.activity == 'swimming':
            if self.place != 'pool':
                missing['place'] = 'Для плавания укажите бассейн и его длину.'
            if not self.swim_pace_seconds_100m or not self.swim_continuous_m:
                missing['swimming_baseline'] = 'Укажите комфортный темп на 100 м и непрерывную дистанцию для расчёта плавательных серий.'
        if self.activity=='cycling' and 'bike' not in self.equipment:
            missing['equipment']='Подтвердите доступный велосипед или велотренажёр.'
        if self.activity=='running' and self.place!='outdoors' and 'treadmill' not in self.equipment:
            missing['equipment']='Для бега укажите уличную площадку или доступную беговую дорожку.'
        return missing
