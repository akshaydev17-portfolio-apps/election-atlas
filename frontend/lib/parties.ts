/* A party of the list, by the code a result carries and the year of that election.
   One code has named two parties over time (`before`, in data/parties.json), so a
   party's name and colour are always asked for with the year. */
import type { Party } from './types.ts';

export function partyAt(parties: readonly Party[], code: string | null | undefined, year: number): Party | undefined {
  const listed = parties.find(p => p.code === code);
  return listed?.before && year < listed.before.year ? parties.find(p => p.code === listed.before!.code) : listed;
}
