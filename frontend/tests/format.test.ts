import {test} from 'node:test'
import assert from 'node:assert/strict'
import {dateText,nameOf,type State} from '../src/types.ts'
test('local dates cross years without conversion to UTC',()=>{
 assert.equal(dateText('2026-12-31'),'31.12')
 assert.equal(dateText('2027-01-01',true),'01.01.2027')
 assert.equal(dateText(null),'—')
})
test('IDs are stable across contacts with duplicate labels',()=>{
 const s={contacts:[{id:'0',name:'Иванов'},{id:'2',name:'Иванов'}]} as unknown as State
 assert.equal(nameOf(s,'2'),'Иванов')
 assert.equal(nameOf(s,'3'),'Не назначен')
})
