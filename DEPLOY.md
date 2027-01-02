# Putting Where Is My Bus online with AWS

There are two ways. The first is meant to cost nothing. The second is a normal server for about $20 a month.

# The free way

There is no server to pay for. Lambda runs the app only while somebody is asking, and gives it a public address with HTTPS. S3 keeps the schedule. It works without the language model, like the server below.

**This has been tested in Amazon's own Lambda image on one computer, but not on AWS yet.** Nobody has checked whether the TTC's live feeds accept requests from AWS's addresses.

## What it costs, checked in January 2027

| Part | What's free | What this uses |
|---|---|---|
| Lambda and its public address | 400,000 GB-seconds and 1 million requests a month, every month | About 180,000 GB-seconds if one person watches the map day and night |
| S3 | Nothing on the Paid plan | About 0.1 GB, which is less than one cent a month |
| Data sent to visitors | 100 GB a month | About 0.5 MB for a first visit |
| Daily jobs, logs and the cost warning | Well inside what's always free | |

| Account | What you pay |
|---|---|
| **Free plan** | **Nothing.** AWS takes any cost out of the credit and can't charge you unless you upgrade. The account closes after 6 months, or when the credit runs out. It's only for people who have never had an AWS account. |
| **Paid plan** | **Less than one cent a month**, and more only if something goes past what's free. |

AWS has no switch that says "never charge me" on the Paid plan, so these take its place:

- **Nothing big is billed by the hour.** There's no server, database or fixed address.
- **It turns itself off.** Every 15 minutes, `bus/guard.py` looks at what was used this month. At half of what's free, the app stops until the next month. If it can't see the numbers, it stops too.
- **About ten copies at once at most**, and each copy answers 20 questions a minute from one visitor.
- **An email at one cent.** It arrives some hours late, because AWS counts costs a few times a day.

There is no firewall in front of it. Somebody who sends a flood of requests can't make it cost much, but can use up the month's share, and then the app is off until the next month.

## 1. Get an account ready

Sign in at [aws.amazon.com](https://aws.amazon.com/) and turn on two-step sign-in. If you've had an account before, open **Billing and Cost Management** first and check that nothing old is still running. On the Free plan, don't select **Upgrade plan**.

## 2. Turn it on

At the top right, choose **US East (N. Virginia)**. Then open **CloudShell**, the `>_` button at the top. It's a terminal that is already signed in, so you never have to make or save any keys. Run:

```bash
git clone https://github.com/gaolihao/where-is-my-bus.git
cd where-is-my-bus
python3 deploy/aws/run.py up
```

It asks for an email address for cost warnings, and prints the web address when it's ready.

## 3. Look after it

| To do this | Run |
|---|---|
| See what it used this month | `python3 deploy/aws/run.py status` |
| Update to the newest version | `git pull && python3 deploy/aws/run.py up` |
| **Delete all of it** | `python3 deploy/aws/run.py down` |

It looks for the TTC's next schedule once a day. After a quiet time the page opens in a few seconds, and the first vehicles or answer take about 10 to 15 seconds. After that answers take about a tenth of a second.

# The server

One small server runs everything: the app, and Caddy, which handles HTTPS. It runs without the language model, which needs a bigger computer. Plain questions, trips, first and last buses, and the map all work without it. It understands less when a question is worded unusually.

**This has been tested in Docker on one computer, but not on AWS yet.**

**Cost, checked in December 2026.** A new AWS account on the Free plan gets $100 of credit and isn't charged anything. The server uses about $20 of it a month: $15 for a `t3.small`, $4 for its address and $1 for 16 GB of disk. After 6 months, or when the credit is used up, AWS closes the account by itself unless you upgrade it to a paid plan. People who have already had an AWS account don't get this.

## 1. Create the account

Go to [aws.amazon.com/free](https://aws.amazon.com/free/), create an account and keep the **Free** plan.

## 2. Start the server

At the top right, choose the region nearest to Toronto: **Canada (Central)** or **US East (Ohio)**. Open **EC2 > Launch instance**:

| Setting | Choose |
|---|---|
| Name | `where-is-my-bus` |
| Image | Ubuntu Server 24.04 LTS |
| Instance type | `t3.small` |
| Key pair | Proceed without a key pair |
| Network | Turn off SSH. Turn on HTTPS and HTTP from the internet |
| Storage | 16 GB, gp3 |
| Advanced details > User data | The two lines below |

```bash
#!/bin/bash
curl -fsSL https://raw.githubusercontent.com/gaolihao/where-is-my-bus/main/deploy/setup.sh | bash
```

Select **Launch instance**. The server installs everything itself, then downloads the TTC's schedule and arranges it. Give it about 15 minutes.

## 3. Open it

Copy the server's **Public IPv4 address**, change the dots to dashes and add `.sslip.io`. For `203.0.113.7`, open `https://203-0-113-7.sslip.io`.

## Looking after it

To run commands on the server, first let the browser terminal in: open the server's **Security** tab, select its security group, and add an inbound rule for **SSH** whose source is the prefix list named `com.amazonaws.<region>.ec2-instance-connect`. Then select **Connect > EC2 Instance Connect**.

| To do this | Run |
|---|---|
| Update to the newest version | `sudo bash /opt/where-is-my-bus/deploy/setup.sh` |
| See how the setup went | `sudo tail -50 /var/log/cloud-init-output.log` |
| See what the app is doing | `cd /opt/where-is-my-bus && sudo docker compose logs --tail 50 bus` |
| See how accurate the live times are | `cd /opt/where-is-my-bus && sudo docker compose exec bus python -m bus.measure` |

- It gets each new schedule by itself.
- **Restarting** the server keeps its address. **Stopping** and starting it gives a new one, so run the update command again afterwards.
- To add a language model, put `BUS_MODEL_URL`, `BUS_MODEL` and `BUS_MODEL_KEY` in `/opt/where-is-my-bus/.env` and run the update command. Any service with the common "chat completions" format works. Set a spending limit there first, because visitors would be using it.
- To stop using credit, **terminate** the server. That deletes what it recorded too.
