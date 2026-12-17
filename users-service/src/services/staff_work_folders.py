"""Role-specific projection; curator personal folders remain separate."""
def primary_work_folder(profile,rows):
 education=[r for r in rows if r.role_code=='educational_work_responsible']
 if education:return {'primary_work_folder_url':education[0].folder_url,'primary_work_folder_role':'educational_work_responsible'}
 return {'primary_work_folder_url':profile.personal_folder_url or'','primary_work_folder_role':'curator'if profile.personal_folder_url else''}
