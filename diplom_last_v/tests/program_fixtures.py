"""Concrete timed walking/running fixtures for the pre-existing web workflow tests."""
from app.core.coach_agent import DetailedAssessment, DetailedWeekPlan
from app.core.training_program import DetailedSession, DetailedAdjustment, ExerciseSet

PROFILE = dict(primary_goal='endurance',level='beginner',place='outdoors',activity='running',
               limitations='Ограничений нет со слов спортсмена.')


def exercises(blocks):
    phases=('warmup','main','cooldown')
    return [ExerciseSet(exercise_id='easy_walk',phase=phase,sets=1,repetitions=None,distance_m=None,
                        work_seconds=block.minutes*60-(45 if index else 0),rest_seconds=0,effort=3)
            for index,(phase,block) in enumerate(zip(phases,blocks))]


def Session(*,blocks,**kwargs):
    return DetailedSession(**kwargs,focus='Ровная ходьба для общей выносливости.',exercises=exercises(blocks))


def Adjustment(*,blocks,**kwargs):
    return DetailedAdjustment(**kwargs,focus='Сократить нагрузку, сохранив ровную ходьбу.',exercises=exercises(blocks))


Assessment=DetailedAssessment
WeekPlan=DetailedWeekPlan
