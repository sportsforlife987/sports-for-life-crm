"""Read-only full-population LeadSquared reconciliation; no credentials in output."""
import csv
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from backend import app
from backend import crm_store
from backend import live_crm
from backend import sports_centres
from backend import sports_flow


def verify():
    started = datetime.now(timezone.utc).isoformat()
    keys = app.configured_keys()
    if not keys:
        raise ValueError('LeadSquared credentials are not configured.')
    live_crm.initialize()
    with live_crm.connect() as con:
        integrity = con.execute('PRAGMA quick_check').fetchone()[0]
        dangling = con.execute('SELECT COUNT(*) FROM current c LEFT JOIN raw r ON r.id=c.raw_id WHERE r.id IS NULL OR c.lead_key!=r.lead_key').fetchone()[0]
    fresh = {}; duplicate_pages = 0; reported = None
    columns = sorted(set(live_crm.FIELD_MAP.values()) | {'ProspectID','Mobile','OwnerIdName','OwnerId'})
    for page in range(1,10001):
        response = app.api_call(keys,'LeadManagement.svc/Leads.Get',{
            'Parameter':{'LookupName':'CreatedOn','LookupValue':'1900-01-01 00:00:00','SqlOperator':'>='},
            'Columns':{'Include_CSV':','.join(columns)},
            'Sorting':{'ColumnName':'ProspectAutoId','Direction':'0'},
            'Paging':{'PageIndex':page,'PageSize':1000}})
        rows, total = app.normalize_leads(response)
        if total is not None:reported=total
        for row in rows:
            key = crm_store.identity(row.get('ProspectAutoId'))
            if key is None:raise ValueError('API returned a lead without Lead Number.')
            duplicate_pages += key in fresh
            fresh[key] = row
        if page % 10 == 0:print(f'Checked API page {page}: {len(fresh)} distinct leads',flush=True)
        if len(rows)<1000 or total is not None and page*1000>=total:break
    else:raise ValueError('Full API verification did not finish pagination.')
    with live_crm.connect() as con:
        cached={r[0]:json.loads(r[1]) for r in con.execute('SELECT lead_key,payload FROM api_records')}
        current={r['lead_key']:dict(r) for r in con.execute('SELECT c.lead_key,c.trial_done,r.created,r.modified,r.payload FROM current c JOIN raw r ON r.id=c.raw_id')}
        refs=dict(con.execute('SELECT lead_key,centre FROM sports_reference_centres'))
        aliases=dict(con.execute('SELECT source,target FROM sports_locations'))
        activities={name:{r[0]:json.loads(r[1]) for r in con.execute(f'SELECT prospect_id,payload FROM {name}_latest')} for name in ('phone','trial','registration','payment')}
        sync_meta=dict(con.execute('SELECT key,value FROM sync_meta'))
    field_diffs=Counter();changed_ids=[]
    for key in fresh.keys()&cached.keys():
        fresh_row=live_crm.map_row(fresh[key]);old=live_crm.map_row(cached[key])
        changed=[h for h in fresh_row if fresh_row[h]!=old[h]]
        if changed:changed_ids.append(key);field_diffs.update(changed)
    projection_diffs=Counter();bad_ids=[];bad_dates=Counter();missing_manual=[]
    for key,source in cached.items():
        expected=live_crm.map_row(source);prospect=str(source.get('ProspectID','')).casefold();registration_amount=''
        for prefix in ('phone','trial','registration','payment'):
            projection=activities[prefix].get(prospect,{})
            if prefix=='registration':registration_amount=projection.get('Total Amount Paid','')
            expected.update(projection)
        if registration_amount not in ('',None):expected['Total Amount Paid']=registration_amount
        if key not in current:bad_ids.append(key);continue
        actual=json.loads(current[key]['payload'])
        projection_diffs.update(h for h in expected if expected[h]!=actual.get(h,''))
    for key,rec in current.items():
        payload=json.loads(rec['payload'])
        if crm_store.identity(payload.get('Lead Number'))!=key:bad_ids.append(key)
        for field,column in [('Created On','created'),('Modified On','modified')]:
            value=payload.get(field,'')
            indexed=crm_store.clean_value(field,value) if key.startswith('manual') else value
            if indexed!=rec[column]:bad_dates[field]+=1
    # Re-read the source workbook independently to check every installed assignment.
    reference_path=Path(r'C:\Users\biswajit.das\Downloads\Master_CRM_File_Optimized V3 (1).xlsx')
    rows=crm_store.workbook_rows(reference_path,'Unique_Leads');headers=next(rows)[0];expected_refs={};manual_ids=set()
    for values,_ in rows:
        row=dict(zip(headers,values));key=crm_store.identity(row.get('Lead Number'))
        if key is None:continue
        expected_refs[key]=str(row.get('Location (Mapped)',''))
        if key.startswith('manual'):manual_ids.add(key)
    reference_mismatches=sum(refs.get(k)!=v for k,v in expected_refs.items())+len(refs.keys()-expected_refs.keys())
    missing_manual=sorted(manual_ids-current.keys())
    classifications=Counter();origins=Counter();centres=Counter();review=[]
    for key,rec in current.items():
        if rec['created']<'2026-04-01':continue
        raw=json.loads(rec['payload']);row=raw if key.startswith('manual') else crm_store.unique_row(raw,rec['trial_done'],{})
        centre,origin=sports_centres.resolve(key,row.get('Location',''),refs,aliases)
        status='No centre in reference' if centre=='Centre not recorded' else 'Reference classification 0' if centre=='0' else 'Needs mapping' if centre=='Unmapped centre' else 'Assigned centre'
        classifications[status]+=1;origins[origin]+=1;centres[centre]+=1
        review.append({'Lead Number':raw['Lead Number'],'Source':'Manual' if key.startswith('manual') else 'API','Sport':row.get('Sports',''),'Created On':rec['created'],'API Location':raw.get('Location',''),'API Training Centre':raw.get('Training Centre',''),'Report Centre':centre,'Assignment Source':origin,'Status':status})
    pivot=sports_flow.pivot(report='leads',centre_basis='mapped',start='2026-04-01')
    total=len(review)
    reconciles=total==pivot['report_count']==sum(centres.values())==sum(r['total'] for r in pivot['rows'])==sum(c['total'] for r in pivot['rows'] for c in r['centres'])
    result={'checked_started_utc':started,'checked_finished_utc':datetime.now(timezone.utc).isoformat(),'database_integrity':integrity,'broken_current_links':dangling,
        'fresh_api_leads':len(fresh),'api_reported_total':reported,'duplicate_ids_in_api_pages':duplicate_pages,'cached_api_leads':len(cached),
        'api_ids_not_cached':len(fresh.keys()-cached.keys()),'retained_cached_ids_not_returned_by_api':len(cached.keys()-fresh.keys()),
        'fresh_vs_cached_changed_leads':len(changed_ids),'fresh_vs_cached_changed_fields':dict(field_diffs),
        'stored_projection_field_mismatches':dict(projection_diffs),'identity_errors':len(bad_ids),'indexed_date_mismatches':dict(bad_dates),
        'reference_assignments':len(refs),'reference_assignment_mismatches':reference_mismatches,'reference_manual_ids':len(manual_ids),'missing_reference_manual_ids':len(missing_manual),
        'since_april_total':total,'centre_classifications':dict(classifications),'centre_assignment_sources':dict(origins),'report_totals_reconcile':reconciles,
        'activity_cache_counts':{k:len(v) for k,v in activities.items()},'sync_watermarks':{k:v for k,v in sync_meta.items() if k.endswith('completed_at')},
        'unverified_api_columns':live_crm.summary()['unavailable_columns'],
        'limits':['API pagination is not a frozen snapshot. Differences may include changes during the check.','Activity caches are checked for stored projection consistency, not independently re-exported historical activity parity.','Reference centre assignments intentionally override current API centre values.']}
    out=Path('outputs');out.mkdir(exist_ok=True)
    (out/'website_data_verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    with (out/'centre_mapping_review.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.DictWriter(handle,fieldnames=list(review[0]));writer.writeheader();writer.writerows(review)
    with (out/'centre_mapping_totals.csv').open('w',encoding='utf-8-sig',newline='') as handle:
        writer=csv.writer(handle);writer.writerow(['Mapped centre','Unique leads since 1 April 2026']);writer.writerows(sorted(centres.items()))
    print(json.dumps(result,indent=2),flush=True)


if __name__=='__main__':verify()
