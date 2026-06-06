export type HKSeverity = 'Critical' | 'High' | 'Moderate' | 'Low';
export type HKAmbulanceStatus = 'Available' | 'En route' | 'Transporting' | 'At hospital' | 'Out of service';
export type HKHospitalStatus = 'Normal' | 'Busy' | 'Critical Load';

export interface HKHospital {
  id: string;
  name: string;
  nameZh: string;
  district: string;
  lat: number;
  lng: number;
  status: HKHospitalStatus;
  occupancy: number;
  waitTime: number;
  queue: number;
  diversion: boolean;
  beds: number;
  specialties: string[];
}

export interface HKAmbulance {
  id: string;
  status: HKAmbulanceStatus;
  lat: number;
  lng: number;
  destinationHospitalId?: string;
  speed: number;
  eta?: string;
  fuel: number;
}

export interface HKIncident {
  id: string;
  type: string;
  locationName: string;
  locationNameZh: string;
  lat: number;
  lng: number;
  severity: HKSeverity;
  timeSince: string;
  eta: string;
  status: string;
}

export interface StreetViewScene {
  id: string;
  name: string;
  nameZh: string;
  district: string;
  lat: number;
  lng: number;
  photos: { url: string; caption: string; heading: string }[];
}

// ── Hospitals ────────────────────────────────────────────────────────────────

export const hkHospitals: HKHospital[] = [
  {
    id: 'QMH',
    name: 'Queen Mary Hospital',
    nameZh: '瑪麗醫院',
    district: 'Pok Fu Lam',
    lat: 22.2693, lng: 114.1295,
    status: 'Busy',
    occupancy: 87, waitTime: 142, queue: 6,
    diversion: false, beds: 1400,
    specialties: ['Trauma', 'Cardiology', 'Neurology', 'Oncology'],
  },
  {
    id: 'PMH',
    name: 'Princess Margaret Hospital',
    nameZh: '瑪嘉烈醫院',
    district: 'Kwai Chung',
    lat: 22.3426, lng: 114.1344,
    status: 'Normal',
    occupancy: 74, waitTime: 98, queue: 3,
    diversion: false, beds: 1400,
    specialties: ['Cardiac Surgery', 'Orthopaedics', 'Paediatrics'],
  },
  {
    id: 'QEH',
    name: 'Queen Elizabeth Hospital',
    nameZh: '伊利沙伯醫院',
    district: 'Yau Ma Tei',
    lat: 22.3110, lng: 114.1742,
    status: 'Critical Load',
    occupancy: 97, waitTime: 263, queue: 11,
    diversion: true, beds: 1800,
    specialties: ['A&E', 'Trauma', 'Burns', 'Transplant'],
  },
  {
    id: 'PWH',
    name: 'Prince of Wales Hospital',
    nameZh: '威爾斯親王醫院',
    district: 'Sha Tin',
    lat: 22.3818, lng: 114.2044,
    status: 'Busy',
    occupancy: 91, waitTime: 187, queue: 8,
    diversion: false, beds: 1400,
    specialties: ['A&E', 'Paediatrics', 'Neurosurgery'],
  },
  {
    id: 'PYNEH',
    name: 'Pamela Youde Nethersole E.H.',
    nameZh: '東區尤德夫人那打素醫院',
    district: 'Chai Wan',
    lat: 22.2647, lng: 114.2381,
    status: 'Normal',
    occupancy: 68, waitTime: 76, queue: 2,
    diversion: false, beds: 800,
    specialties: ['A&E', 'Medicine', 'Surgery'],
  },
  {
    id: 'UCH',
    name: 'United Christian Hospital',
    nameZh: '基督教聯合醫院',
    district: 'Kwun Tong',
    lat: 22.3229, lng: 114.2262,
    status: 'Normal',
    occupancy: 72, waitTime: 89, queue: 4,
    diversion: false, beds: 800,
    specialties: ['A&E', 'Accident & Emergency', 'Medicine'],
  },
  {
    id: 'TMH',
    name: 'Tuen Mun Hospital',
    nameZh: '屯門醫院',
    district: 'Tuen Mun',
    lat: 22.3962, lng: 113.9754,
    status: 'Busy',
    occupancy: 85, waitTime: 156, queue: 7,
    diversion: false, beds: 1600,
    specialties: ['A&E', 'Oncology', 'Psychiatry'],
  },
  {
    id: 'YCH',
    name: 'Yan Chai Hospital',
    nameZh: '仁濟醫院',
    district: 'Tsuen Wan',
    lat: 22.3697, lng: 114.1143,
    status: 'Normal',
    occupancy: 63, waitTime: 64, queue: 1,
    diversion: false, beds: 800,
    specialties: ['Medicine', 'Surgery', 'Orthopaedics'],
  },
];

// ── Ambulances ───────────────────────────────────────────────────────────────

export const hkAmbulances: HKAmbulance[] = [
  { id: 'AMB-K01', status: 'En route',      lat: 22.3050, lng: 114.1720, destinationHospitalId: 'QEH',  speed: 60, eta: '4 min', fuel: 78 },
  { id: 'AMB-K02', status: 'Available',     lat: 22.3220, lng: 114.1900, speed: 0, fuel: 90 },
  { id: 'AMB-K03', status: 'Transporting',  lat: 22.3350, lng: 114.2000, destinationHospitalId: 'PWH',  speed: 45, eta: '6 min', fuel: 55 },
  { id: 'AMB-HK1', status: 'Available',     lat: 22.2800, lng: 114.1500, speed: 0, fuel: 95 },
  { id: 'AMB-HK2', status: 'En route',      lat: 22.2720, lng: 114.1400, destinationHospitalId: 'QMH',  speed: 55, eta: '3 min', fuel: 68 },
  { id: 'AMB-HK3', status: 'At hospital',   lat: 22.2693, lng: 114.1295, destinationHospitalId: 'QMH',  speed: 0, fuel: 100 },
  { id: 'AMB-NT1', status: 'Available',     lat: 22.3700, lng: 114.1100, speed: 0, fuel: 85 },
  { id: 'AMB-NT2', status: 'En route',      lat: 22.3900, lng: 113.9900, destinationHospitalId: 'TMH',  speed: 50, eta: '5 min', fuel: 72 },
  { id: 'AMB-CW1', status: 'Transporting',  lat: 22.2900, lng: 114.2200, destinationHospitalId: 'PYNEH', speed: 40, eta: '8 min', fuel: 43 },
  { id: 'AMB-OOS', status: 'Out of service', lat: 22.3180, lng: 114.1680, speed: 0, fuel: 12 },
];

// ── Incidents ────────────────────────────────────────────────────────────────

export const hkIncidents: HKIncident[] = [
  {
    id: 'INC-HK01', type: 'Cardiac Arrest',
    locationName: 'Nathan Road, Mong Kok', locationNameZh: '旺角彌敦道',
    lat: 22.3193, lng: 114.1694,
    severity: 'Critical', timeSince: '2m 14s', eta: '3 min', status: 'Dispatched',
  },
  {
    id: 'INC-HK02', type: 'Multi-vehicle Collision',
    locationName: 'Lung Cheung Road, Wong Tai Sin', locationNameZh: '黃大仙龍翔道',
    lat: 22.3420, lng: 114.2010,
    severity: 'High', timeSince: '5m 30s', eta: '7 min', status: 'Assigned',
  },
  {
    id: 'INC-HK03', type: 'Stroke Symptoms',
    locationName: 'Hennessy Road, Wan Chai', locationNameZh: '灣仔軒尼詩道',
    lat: 22.2796, lng: 114.1730,
    severity: 'High', timeSince: '1m 45s', eta: '5 min', status: 'Unassigned',
  },
  {
    id: 'INC-HK04', type: 'Fall from Height',
    locationName: 'Tung Chung New Town', locationNameZh: '東涌新市鎮',
    lat: 22.2896, lng: 113.9438,
    severity: 'Moderate', timeSince: '8m 12s', eta: '11 min', status: 'Assigned',
  },
  {
    id: 'INC-HK05', type: 'Drowning',
    locationName: 'Repulse Bay Beach', locationNameZh: '淺水灣泳灘',
    lat: 22.2363, lng: 114.1965,
    severity: 'Critical', timeSince: '1m 02s', eta: '9 min', status: 'Dispatched',
  },
];

// ── ED Pressure Predictions ──────────────────────────────────────────────────

export type PressureState = 'low' | 'moderate' | 'high' | 'critical';

export interface HospitalPrediction {
  hospitalId: string;
  currentValueMinutes: number;
  predictedValueMinutes1h: number;
  predictedValueMinutes3h: number;
  currentPressureState: PressureState;
  predictedPressureState1h: PressureState;
  predictedPressureState3h: PressureState;
  sourceUpdateTime: string;
  modelName: string;
  isLive: boolean;
}

// Thresholds: low ≤30, moderate ≤60, high ≤120, critical >120
export const hkPredictions: HospitalPrediction[] = [
  { hospitalId: 'QMH', currentValueMinutes: 142, predictedValueMinutes1h: 168, predictedValueMinutes3h: 185,
    currentPressureState: 'critical', predictedPressureState1h: 'critical', predictedPressureState3h: 'critical',
    sourceUpdateTime: '14:32', modelName: 'GRU-delta', isLive: true },
  { hospitalId: 'PMH', currentValueMinutes: 98, predictedValueMinutes1h: 85, predictedValueMinutes3h: 72,
    currentPressureState: 'high', predictedPressureState1h: 'high', predictedPressureState3h: 'high',
    sourceUpdateTime: '14:32', modelName: 'BT-delta', isLive: true },
  { hospitalId: 'QEH', currentValueMinutes: 263, predictedValueMinutes1h: 290, predictedValueMinutes3h: 315,
    currentPressureState: 'critical', predictedPressureState1h: 'critical', predictedPressureState3h: 'critical',
    sourceUpdateTime: '14:32', modelName: 'GRU-delta', isLive: true },
  { hospitalId: 'PWH', currentValueMinutes: 187, predictedValueMinutes1h: 205, predictedValueMinutes3h: 190,
    currentPressureState: 'critical', predictedPressureState1h: 'critical', predictedPressureState3h: 'critical',
    sourceUpdateTime: '14:32', modelName: 'BT-delta', isLive: true },
  { hospitalId: 'PYNEH', currentValueMinutes: 76, predictedValueMinutes1h: 68, predictedValueMinutes3h: 52,
    currentPressureState: 'high', predictedPressureState1h: 'high', predictedPressureState3h: 'moderate',
    sourceUpdateTime: '14:32', modelName: 'GRU-delta', isLive: true },
  { hospitalId: 'UCH', currentValueMinutes: 89, predictedValueMinutes1h: 102, predictedValueMinutes3h: 115,
    currentPressureState: 'high', predictedPressureState1h: 'high', predictedPressureState3h: 'high',
    sourceUpdateTime: '14:32', modelName: 'BT-delta', isLive: true },
  { hospitalId: 'TMH', currentValueMinutes: 156, predictedValueMinutes1h: 142, predictedValueMinutes3h: 128,
    currentPressureState: 'critical', predictedPressureState1h: 'critical', predictedPressureState3h: 'critical',
    sourceUpdateTime: '14:32', modelName: 'GRU-delta', isLive: true },
  { hospitalId: 'YCH', currentValueMinutes: 64, predictedValueMinutes1h: 55, predictedValueMinutes3h: 44,
    currentPressureState: 'high', predictedPressureState1h: 'moderate', predictedPressureState3h: 'moderate',
    sourceUpdateTime: '14:32', modelName: 'BT-delta', isLive: true },
];

// ── Street View Scenes ───────────────────────────────────────────────────────

export const streetViewScenes: StreetViewScene[] = [
  {
    id: 'sv-mongkok',
    name: 'Mong Kok — Nathan Road', nameZh: '旺角彌敦道',
    district: 'Mong Kok',
    lat: 22.3193, lng: 114.1694,
    photos: [
      { url: 'https://images.unsplash.com/photo-1775386593642-032772555114?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwxfHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Nathan Road neon lights looking north', heading: 'N' },
      { url: 'https://images.unsplash.com/photo-1773558976937-b103946852c5?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwyfHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Street-level illuminated signage', heading: 'E' },
      { url: 'https://images.unsplash.com/photo-1777877249837-1b6cd894ae6e?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwzfHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Bustling evening pedestrian scene', heading: 'S' },
      { url: 'https://images.unsplash.com/photo-1770216270243-076522b8a069?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHw0fHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Neon glow reflecting on wet pavement', heading: 'W' },
    ],
  },
  {
    id: 'sv-tsimshatsui',
    name: 'Tsim Sha Tsui Promenade', nameZh: '尖沙咀海濱',
    district: 'Tsim Sha Tsui',
    lat: 22.2988, lng: 114.1755,
    photos: [
      { url: 'https://images.unsplash.com/photo-1759997955790-79d5b7d9c8ac?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwyfHxIb25nJTIwS29uZyUyMEtvd2xvb24lMjBtYXJrZXQlMjBzdHJlZXQlMjBkYXl0aW1lfGVufDF8fHx8MTc4MDc1NDQ2MHww&ixlib=rb-4.1.0&q=80&w=1080', caption: 'TST street scene looking towards harbour', heading: 'S' },
      { url: 'https://images.unsplash.com/photo-1778274698947-ffe5199a09a5?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHw1fHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Tram tracks through Kowloon', heading: 'N' },
      { url: 'https://images.unsplash.com/photo-1768293155355-47cb4811ac0b?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHw2fHxIb25nJTIwS29uZyUyMHN0cmVldCUyMGxldmVsJTIwdXJiYW4lMjBuaWdodHxlbnwxfHx8fDE3ODA3NTQ0NTd8MA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Red neon corner building', heading: 'E' },
    ],
  },
  {
    id: 'sv-victoria',
    name: 'Victoria Harbour', nameZh: '維多利亞港',
    district: 'Central',
    lat: 22.2924, lng: 114.1571,
    photos: [
      { url: 'https://images.unsplash.com/photo-1646062142799-73dd49cf315a?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwxfHxIb25nJTIwS29uZyUyMFZpY3RvcmlhJTIwSGFyYm91ciUyMHNreWxpbmUlMjBhZXJpYWx8ZW58MXx8fHwxNzgwNzU0NDYwfDA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Victoria Harbour panorama from Kowloon', heading: 'S' },
      { url: 'https://images.unsplash.com/photo-1619187269972-267d2b78a423?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwyfHxIb25nJTIwS29uZyUyMFZpY3RvcmlhJTIwSGFyYm91ciUyMHNreWxpbmUlMjBhZXJpYWx8ZW58MXx8fHwxNzgwNzU0NDYwfDA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Aerial view of HK Island at night', heading: 'W' },
      { url: 'https://images.unsplash.com/photo-1507941097613-9f2157b69235?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwzfHxIb25nJTIwS29uZyUyMFZpY3RvcmlhJTIwSGFyYm91ciUyMHNreWxpbmUlMjBhZXJpYWx8ZW58MXx8fHwxNzgwNzU0NDYwfDA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Harbour from above with green hills', heading: 'N' },
      { url: 'https://images.unsplash.com/photo-1506970845246-18f21d533b20?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHw0fHxIb25nJTIwS29uZyUyMFZpY3RvcmlhJTIwSGFyYm91ciUyMHNreWxpbmUlMjBhZXJpYWx8ZW58MXx8fHwxNzgwNzU0NDYwfDA&ixlib=rb-4.1.0&q=80&w=1080', caption: 'High-rise skyline from harbour edge', heading: 'E' },
    ],
  },
  {
    id: 'sv-wanchai',
    name: 'Wan Chai Market', nameZh: '灣仔街市',
    district: 'Wan Chai',
    lat: 22.2770, lng: 114.1730,
    photos: [
      { url: 'https://images.unsplash.com/photo-1777877249693-a05e14a42b9a?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHw0fHxIb25nJTIwS29uZyUyMEtvd2xvb24lMjBtYXJrZXQlMjBzdHJlZXQlMjBkYXl0aW1lfGVufDF8fHx8MTc4MDc1NDQ2MHww&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Wan Chai evening nightlife strip', heading: 'E' },
      { url: 'https://images.unsplash.com/photo-1554901106-54163e748979?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwxfHxIb25nJTIwS29uZyUyMEtvd2xvb24lMjBtYXJrZXQlMjBzdHJlZXQlMjBkYXl0aW1lfGVufDF8fHx8MTc4MDc1NDQ2MHww&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Wet market crowd, Wan Chai', heading: 'N' },
      { url: 'https://images.unsplash.com/photo-1711591610691-58ae40d5f81f?crop=entropy&cs=tinysrgb&fit=max&fm=jpg&ixid=M3w3Nzg4Nzd8MHwxfHNlYXJjaHwzfHxIb25nJTIwS29uZyUyMEtvd2xvb24lMjBtYXJrZXQlMjBzdHJlZXQlMjBkYXl0aW1lfGVufDF8fHx8MTc4MDc1NDQ2MHww&ixlib=rb-4.1.0&q=80&w=1080', caption: 'Night market stalls and lanterns', heading: 'W' },
    ],
  },
];
