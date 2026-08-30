// このファイルは tools/build_catalog.cjs が生成しています。直接編集しないでください。
// 正本: addon/BgmJukeboxBP/data/bgm_catalog.json

export const CATALOG = {
  "categories": [
    {
      "id": "sample_records",
      "display_name": "サンプル: レコード",
      "songs": [
        {
          "id": "sample_cat",
          "display_name": "Cat",
          "sound_event": "record.cat",
          "duration_seconds": 185,
          "loop": true,
          "volume": 1
        },
        {
          "id": "sample_mellohi",
          "display_name": "Mellohi",
          "sound_event": "record.mellohi",
          "duration_seconds": 96,
          "loop": false,
          "volume": 1
        },
        {
          "id": "sample_stal",
          "display_name": "Stal",
          "sound_event": "record.stal",
          "duration_seconds": 150,
          "loop": false,
          "volume": 0.8
        },
        {
          "id": "sample_chirp",
          "display_name": "Chirp",
          "sound_event": "record.chirp",
          "duration_seconds": 185,
          "loop": false,
          "volume": 1
        }
      ]
    },
    {
      "id": "sample_calm",
      "display_name": "サンプル: 静かな曲",
      "songs": [
        {
          "id": "sample_13",
          "display_name": "13",
          "sound_event": "record.13",
          "duration_seconds": 178,
          "loop": true,
          "volume": 0.7
        },
        {
          "id": "sample_far",
          "display_name": "Far",
          "sound_event": "record.far",
          "duration_seconds": 174,
          "loop": false,
          "volume": 1
        },
        {
          "id": "sample_wait",
          "display_name": "Wait",
          "sound_event": "record.wait",
          "duration_seconds": 238,
          "loop": false,
          "volume": 1
        }
      ]
    }
  ]
};

/** sound_definitions.json で定義済み + 外部既知のサウンドイベント名。 */
export const SOUND_EVENTS = [
  "record.13",
  "record.cat",
  "record.chirp",
  "record.far",
  "record.mellohi",
  "record.stal",
  "record.wait"
];
