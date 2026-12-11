/* Presentation thresholds are independent of model sampling and certainty proofs. */
(function (root) {
  'use strict';
  const config = Object.freeze({
    secure: 0.95,
    favorite: 0.8,
    battle: 0.4,
    chase: 0.1,
    divisionLeader: 0.8,
    divisionChallenger: 0.4,
    relegationTeams: 4,
    relegatedTeams: 3,
  });
  function classify(
    team,
    { teamCount = 16, playoffPlaces = 7, regularSeasonComplete = false } = {}
  ) {
    const q = team.qualification || {},
      p = team.playoffOdds,
      d = team.divisionTitleOdds;
    const rank = Number.isInteger(team.rank) && team.rank > 0 ? team.rank : null;
    const inPlayoffs = rank !== null && rank <= playoffPlaces;
    const relegationLine = teamCount - config.relegationTeams;
    const result = (label, detail, tone, icon, reason) => ({ label, detail, tone, icon, reason });
    if (q.divisionClinched)
      return result(
        '锁定分区冠军',
        '季后赛资格已锁定',
        'champion',
        '🏆',
        '即使剩余比赛全负，同区对手也无法按当前赛制超越；由战绩边界核验。'
      );
    if (q.playoffClinched)
      return result(
        '锁定季后赛',
        '最终种子仍待确定',
        'clinched',
        '🔒',
        '由剩余赛程和战绩边界确认晋级，不是把模拟概率视为确定结果。'
      );
    if (rank !== null && rank > relegationLine)
      return result(
        regularSeasonComplete ? '进入保级赛' : '暂列保级区',
        q.eliminated ? '已无缘季后赛' : '最终席位尚未确定',
        'relegation',
        '⚠️',
        `当前第${rank}名，位于倒数${config.relegationTeams}名。最终这${config.relegationTeams}队参加保级赛，${config.relegatedTeams}队降级；当前排名不代表已降级。`
      );
    if (rank === relegationLine && !regularSeasonComplete)
      return result(
        '保级线边缘',
        q.eliminated ? '已无缘季后赛' : '当前在保级区之外',
        'eliminated',
        '🛡️',
        '当前恰在倒数四名之外，后续排名可能进入保级区；并非已确定参加保级赛。'
      );
    if (q.eliminated)
      return result(
        '已无缘季后赛',
        regularSeasonComplete ? '常规赛排位已确定' : '继续争取安全排位',
        'eliminated',
        '⛔',
        '即使剩余比赛全胜，也无法获得分区冠军或足够高的其他席位；由战绩边界核验。'
      );
    if (typeof p !== 'number' || !Number.isFinite(p) || p < 0 || p > 1)
      return result(
        inPlayoffs ? '当前季后赛区' : '当前追赶区',
        '概率暂不可用',
        'neutral',
        '—',
        '等待完整数据后重新判断概率状态。'
      );
    let label, tone, icon;
    if (p >= config.secure) {
      label = '席位稳固';
      tone = 'secure';
      icon = '🔒';
    } else if (p >= config.favorite) {
      label = '晋级热门';
      tone = 'favorite';
      icon = '🔥';
    } else if (p >= config.battle) {
      label = '席位混战';
      tone = 'battle';
      icon = '⚡';
    } else if (p >= config.chase) {
      label = '逆袭追赶';
      tone = 'chase';
      icon = '🏃';
    } else {
      label = '晋级渺茫';
      tone = 'longshot';
      icon = '△';
    }
    const division =
      typeof d === 'number' && d >= config.divisionLeader
        ? '分区领跑'
        : typeof d === 'number' && d >= config.divisionChallenger
          ? '争夺分区冠军'
          : null;
    return result(
      label,
      division || (inPlayoffs ? '当前季后赛区' : '当前追赶区'),
      tone,
      icon,
      '根据未经四舍五入的模型概率划分；稳固与领跑不等于数学锁定。'
    );
  }
  const api = { config, classify };
  root.JFFLSeatStatus = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
