export type Visibility = { reader: boolean; characters: string[] };
export type MapPin = {
  entity_id: string;
  parent_entity_id: string | null;
  x: number;
  y: number;
};
export type Route = {
  id: string;
  from_id: string;
  to_id: string;
  label: string;
  one_way: boolean;
  availability: string;
  conditions: string;
  distance_km: number | null;
  travel_hours: number | null;
  speed_kmh: number | null;
  visibility: Visibility;
};
export type MapSheet = {
  id: string;
  name: string;
  parent_map_id: string | null;
  story: {
    axis: string | null;
    start: number | null;
    end: number | null;
    label: string;
  };
  narrative: { chapter: number; scene: number };
  pins: MapPin[];
  routes: Route[];
  regions: {
    faction_id: string;
    label: string;
    points: number[][];
    visibility: Visibility;
  }[];
  image_base64: string | null;
  image_sha256: string | null;
  background_public: boolean;
};
export type Calendar = {
  id: string;
  name: string;
  era: string;
  year_name: string;
  months: { name: string; days: number }[];
  weekdays: string[];
  mapping_note: string;
};
export type DateEvent = {
  id: string;
  entity_id: string | null;
  title: string;
  calendar_id: string | null;
  year: number | null;
  month: number | null;
  day: number | null;
  original: string;
  relative_to: string | null;
  relative_days: number | null;
  uncertainty: string;
  narrative: { chapter: number; scene: number };
  visibility: Visibility;
};
export type Atlas = {
  maps: MapSheet[];
  calendars: Calendar[];
  events: DateEvent[];
};
export const blankAtlas: Atlas = { maps: [], calendars: [], events: [] };
