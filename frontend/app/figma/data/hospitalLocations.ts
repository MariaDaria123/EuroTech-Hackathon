export interface HospitalLocation {
  lat: number;
  lng: number;
  nameZh: string;
  district: string;
}

export const HOSPITAL_LOCATIONS: Record<string, HospitalLocation> = {
  'Alice Ho Miu Ling Nethersole Hospital':   { lat: 22.4489, lng: 114.1642, nameZh: '那打素醫院',               district: 'Tai Po'          },
  'Caritas Medical Centre':                  { lat: 22.3397, lng: 114.1398, nameZh: '明愛醫院',               district: 'Sham Shui Po'    },
  'Kwong Wah Hospital':                      { lat: 22.3242, lng: 114.1733, nameZh: '廣華醫院',               district: 'Mong Kok'        },
  'North District Hospital':                 { lat: 22.5075, lng: 114.1200, nameZh: '北區醫院',               district: 'Sheung Shui'     },
  'North Lantau Hospital':                   { lat: 22.2879, lng: 113.9444, nameZh: '北大嶼山醫院',           district: 'Tung Chung'      },
  'Pamela Youde Nethersole Eastern Hospital':{ lat: 22.2649, lng: 114.2391, nameZh: '東區尤德夫人那打素醫院', district: 'Chai Wan'        },
  'Pok Oi Hospital':                         { lat: 22.4404, lng: 114.0156, nameZh: '博愛醫院',               district: 'Yuen Long'       },
  'Prince of Wales Hospital':                { lat: 22.3820, lng: 114.2044, nameZh: '威爾斯親王醫院',         district: 'Sha Tin'         },
  'Princess Margaret Hospital':              { lat: 22.3435, lng: 114.1354, nameZh: '瑪嘉烈醫院',             district: 'Kwai Chung'      },
  'Queen Elizabeth Hospital':                { lat: 22.3097, lng: 114.1747, nameZh: '伊利沙伯醫院',           district: 'Yau Ma Tei'      },
  'Queen Mary Hospital':                     { lat: 22.2693, lng: 114.1295, nameZh: '瑪麗醫院',               district: 'Pok Fu Lam'      },
  'Ruttonjee Hospital':                      { lat: 22.2758, lng: 114.1826, nameZh: '律敦治醫院',             district: 'Wan Chai'        },
  'St John Hospital':                        { lat: 22.2097, lng: 114.0289, nameZh: '聖約翰醫院',             district: 'Cheung Chau'     },
  'Tin Shui Wai Hospital':                   { lat: 22.4600, lng: 114.0035, nameZh: '天水圍醫院',             district: 'Tin Shui Wai'    },
  'Tseung Kwan O Hospital':                  { lat: 22.3117, lng: 114.2661, nameZh: '將軍澳醫院',             district: 'Tseung Kwan O'   },
  'Tuen Mun Hospital':                       { lat: 22.3940, lng: 113.9726, nameZh: '屯門醫院',               district: 'Tuen Mun'        },
  'United Christian Hospital':               { lat: 22.3229, lng: 114.2262, nameZh: '基督教聯合醫院',         district: 'Kwun Tong'       },
  'Yan Chai Hospital':                       { lat: 22.3698, lng: 114.1143, nameZh: '仁濟醫院',               district: 'Tsuen Wan'       },
};
