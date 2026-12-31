import {test} from 'node:test'
import assert from 'node:assert/strict'
import {attemptLabels,previewGroups,selected,stamp,summary,type StartupConfig} from '../src/maxStartupModel.ts'

const config:StartupConfig = {
  owner:false,personal:true,reminders:false,today:true,overdue:true,soon:false,
  days:[1,3],recipients:['me']
}

test('weekday selection is immutable and leaves no hidden recipients',()=>{
  assert.deepEqual(selected(config.days,1,true),[1,3])
  assert.deepEqual(selected(config.days,1,false),[3])
  assert.deepEqual(config.days,[1,3])
  assert.deepEqual(selected(config.recipients,'me',false),[])
  assert.deepEqual(selected(config.recipients,'0',true),['me','0'])
})

test('consent summary includes only enabled categories and days',()=>{
  assert.equal(summary(config),'Личные сводки исполнителям — Вт, Чт')
  assert.equal(summary({...config,personal:false,reminders:true}),'Напоминания о сроках — Срок сегодня, Срок истёк')
  assert.equal(summary({...config,personal:false}),'')
  assert.match(summary({...config,owner:true,days:[6,0]}),/^Сводка руководителю · Личные сводки исполнителям — Пн, Вс$/)
})

test('duplicate contact names, exact text, zero chat and part order are preserved',()=>{
  const first = {recipient:'Вера',chat:'0',part:1,total:2,text:'1/2\n📝\n<просрочка> & срок ',overdue:['Задача А']}
  const another = {...first,part:1,total:1,chat:'-9007199254740993',text:'Отдельная сводка',overdue:['Задача Б']}
  const last = {...first,part:2,text:'2/2\nНовая строка\n',overdue:[]}
  const groups = previewGroups([first,another,last])
  assert.equal(groups.length,2)
  assert.deepEqual(groups[0].parts,[first,last])
  assert.equal(groups[0].chat,'0')
  assert.equal(groups[1].chat,another.chat)
  assert.deepEqual(groups.map(g=>g.overdue),[['Задача А'],['Задача Б']])
  assert.deepEqual(previewGroups([]),[])
})

test('journal uses the profile zone and distinguishes submission from verification',()=>{
  assert.match(stamp('2026-12-31T21:15:00Z','Europe/Moscow'),/01\.01\.2027.*00:15:00/)
  assert.equal(stamp('2026-12-31T21:15:00Z','Invalid/Unknown'),'2026-12-31 21:15:00 UTC')
  assert.equal(attemptLabels.unknown,'Требует проверки')
  assert.equal(attemptLabels.submitted,'Команда отправки выполнена')
  assert.notEqual(attemptLabels.submitted,attemptLabels.verified)
})
