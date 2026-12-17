"""Current role boundaries; old broad grants do not bypass personal-data scopes."""
GLOBAL_ROLES={'director','deputy_director','academic_office','academic_office_head'}
DEPARTMENT_ROLES={'department_head','deputy_department_head','academic_department_head','academic_acting_department_head','educational_work_responsible'}
ADMISSION_ROLES={'director','deputy_director','department_head','deputy_department_head','academic_department_head','academic_acting_department_head','admission_consultant','admissions_consultant','consultant'}

def bounded_permissions(codes,roles,*,curator=False):
 codes=set(codes);roles=set(roles)
 if 'system.admin'in codes or 'admin'in roles:return codes
 if roles&{'director','deputy_director'}:codes.add('science.publications.search.global')
 else:
  codes.difference_update({'events.manage.global','events.review.global','events.plan.manage.global'})
  if not roles&DEPARTMENT_ROLES:codes.discard('events.manage.unit')
  science=any(c.startswith('science.')for c in codes)
  codes={c for c in codes if not(c.startswith('science.')and c.endswith(('.global','.unit')))}
  if science:codes.add('science.publications.manage.own')
 if not roles&ADMISSION_ROLES:codes={c for c in codes if not c.startswith('admission.')}
 if not roles&GLOBAL_ROLES:
  codes={c for c in codes if not(c.startswith('dialogs.')and c.endswith('.global'))}
  if roles&DEPARTMENT_ROLES:codes.update({'dialogs.view.unit','dialogs.write.unit'})
  else:codes={c for c in codes if not(c.startswith('dialogs.')and c.endswith('.unit'))}
  codes={c for c in codes if not (c.startswith('proactive.')and c.endswith('.global'))}
  codes={c for c in codes if not(c.startswith('profiles.')and c.endswith('.global'))}
  codes={c for c in codes if not(c.startswith(('events.','structure.groups.'))and c.endswith('.global'))}
  codes={c for c in codes if not(c.endswith('.global')and c.startswith(('accounts.','profiles.','access.roles.')))}
  if roles&DEPARTMENT_ROLES:
   codes.update({'profiles.view.unit','structure.groups.view.unit','proactive.reports.view.unit','proactive.achievements.review.unit','events.view.unit','events.manage.unit','science.publications.manage.own','science.publications.view.unit'})
  else:
   codes={c for c in codes if not(c.endswith('.unit')and c.startswith(('profiles.','accounts.','access.roles.')))}
   codes.difference_update({'profiles.view.unit','structure.groups.view.unit','structure.groups.manage.unit','proactive.achievements.review.unit'})
   if 'curator'in roles or(curator and not roles&{'student','student_curator'}):codes.update({'profiles.view.curated','structure.groups.view.curated'})
 return codes
