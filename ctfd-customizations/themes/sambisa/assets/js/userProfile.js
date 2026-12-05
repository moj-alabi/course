import Alpine from "alpinejs";
import CTFd from "./base";
import { colorHash } from "@ctfdio/ctfd-js/ui";
import { getOption as getUserScoreOption } from "./utils/graphs/echarts/userscore";
import { getOption as getCategoryBreakdownOption } from "./utils/graphs/echarts/category-radar";
import { embed } from "./utils/graphs/echarts/index";

window.Alpine = Alpine;

Alpine.data("UserGraphs", () => ({
  solves: {data: []},
  fails: {data: []},
  awards: {data: []},
  challenges: {data: []},
  categoriesCount: 0,
  solveCount: 0,
  failCount: 0,
  awardCount: 0,

  getSolvePercentage(){
    let percent = (this.solveCount / (this.solveCount + this.failCount)) * 100;
    return Math.round(percent);
  },

  getFailPercentage(){
    let percent = (this.failCount / (this.solveCount + this.failCount)) * 100;
    return Math.round(percent);
  },

  getCategoryBreakdown(){
    let categories = [];
    let breakdown = {};

    this.solves.data.map((solve) => {
      categories.push(solve.challenge.category);
    });

    categories.forEach(category => {
      if (category in breakdown) {
        breakdown[category] += 1;
      } else {
        breakdown[category] = 1;
      }
    });

    let data = [];
    for (const property in breakdown) {
      data.push({
        "name": property,
        "count": breakdown[property],
        "percent": (breakdown[property] / categories.length) * 100,
        "color": colorHash(property),
      });
    }

    // console.log("getCategoryBreakdown Data", data);
    return data;
  },

  async init() {
    const userIdAlias = window.USER ? window.USER.id : "me";
    // fetch in parallel; the challenge list is private for visitors who are not logged in
    [this.solves, this.fails, this.awards, this.challenges] = await Promise.all([
      CTFd.pages.users.userSolves(userIdAlias), CTFd.pages.users.userFails(userIdAlias), CTFd.pages.users.userAwards(userIdAlias),
      CTFd.pages.challenges.getChallenges().catch(() => null),
    ]);
    if (!Array.isArray(this.challenges)) {
      // fall back to the categories of the solved challenges
      this.challenges = [...new Map((this.solves.data || []).map(t => [t.challenge_id || t.challenge.id, t.challenge])).values()];
    }
    
    this.solveCount = this.solves.meta.count;
    this.failCount = this.fails.meta.count;
    this.awardCount = this.awards.meta.count;
    this.categoriesCount = new Set(this.challenges.map(challenge => challenge.category)).size;
    
    console.log(this.solves.data);
    
    const user = window.USER || CTFd.user;
    let userScoreOption = getUserScoreOption(
      user.id,
      user.name,
      this.solves.data,
      this.awards.data
    );

    if (this.$refs.scoregraph) {
      embed(this.$refs.scoregraph, userScoreOption);
    }

    if (this.$refs.categoryRadar) {
      const categoryRadarOption = getCategoryBreakdownOption(user.id, user.name, this.solves.data, this.challenges);
      embed(this.$refs.categoryRadar, categoryRadarOption);
    }
  },
}));

Alpine.start();
