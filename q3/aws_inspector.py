import sys
import json
import datetime
import argparse
import os
import boto3
from botocore.exceptions import ClientError, NoCredentialsError
from botocore.config import Config

class DateTimeEncoder(json.JSONEncoder):
    def default(self, obj):
        if isinstance(obj, datetime.datetime):
            return obj.strftime('%Y-%m-%dT%H:%M:%SZ')
        return super(DateTimeEncoder, self).default(obj)

class AWSInspector:
    def __init__(self, region=None):
        self.boto_config = Config(
            region_name=region,
            retries={'max_attempts': 1, 'mode': 'standard'}
        )
        
        try:
            self.session = boto3.Session(region_name=region)
            self.sts = self.session.client('sts', config=self.boto_config)
            self.iam = self.session.client('iam', config=self.boto_config)
            self.ec2 = self.session.client('ec2', config=self.boto_config)
            self.s3 = self.session.client('s3', config=self.boto_config)
            
            self.current_region = self.session.region_name or 'us-east-1'
            
        except Exception as e:
            print(f"[ERROR] Failed to initialize AWS clients: {str(e)}")
            sys.exit(1)

    def check_auth(self):
        try:
            identity = self.sts.get_caller_identity()
            return identity['Account'], identity['Arn']
        except (ClientError, NoCredentialsError) as e:
            print(f"[ERROR] Authentication failed: {str(e)}")
            sys.exit(1)

    def format_date(self, date_obj):
        if not date_obj:
            return None
        return date_obj.strftime('%Y-%m-%dT%H:%M:%SZ')

    def get_iam_users(self):
        users_data = []
        try:
            users = self.iam.list_users()['Users']
            for user in users:
                user_info = {
                    "username": user['UserName'],
                    "user_id": user['UserId'],
                    "arn": user['Arn'],
                    "create_date": self.format_date(user['CreateDate']),
                    "last_activity": self.format_date(user.get('PasswordLastUsed')),
                    "attached_policies": []
                }
                
                try:
                    policies = self.iam.list_attached_user_policies(UserName=user['UserName'])['AttachedPolicies']
                    for policy in policies:
                        user_info['attached_policies'].append({
                            "policy_name": policy['PolicyName'],
                            "policy_arn": policy['PolicyArn']
                        })
                except ClientError as e:
                    print(f"[WARNING] Access denied to list policies for user {user['UserName']}")
                
                users_data.append(user_info)
        except ClientError as e:
            print(f"[WARNING] Access denied for IAM operations - skipping user enumeration")
        return users_data

    def get_ec2_instances(self):
        instances_data = []
        try:
            paginator = self.ec2.get_paginator('describe_instances')
            for page in paginator.paginate():
                for reservation in page['Reservations']:
                    for inst in reservation['Instances']:
                        tags = {t['Key']: t['Value'] for t in inst.get('Tags', [])}
                        
                        inst_info = {
                            "instance_id": inst['InstanceId'],
                            "instance_type": inst['InstanceType'],
                            "state": inst['State']['Name'],
                            "public_ip": inst.get('PublicIpAddress'),
                            "private_ip": inst.get('PrivateIpAddress'),
                            "availability_zone": inst['Placement']['AvailabilityZone'],
                            "launch_time": self.format_date(inst['LaunchTime']),
                            "ami_id": inst['ImageId'],
                            "ami_name": "Unknown",
                            "security_groups": [sg['GroupId'] for sg in inst.get('SecurityGroups', [])],
                            "tags": tags
                        }
                        
                        try:
                            images = self.ec2.describe_images(ImageIds=[inst['ImageId']])['Images']
                            if images:
                                inst_info['ami_name'] = images[0].get('Name', 'Unknown')
                        except ClientError:
                            pass
                            
                        instances_data.append(inst_info)
        except ClientError as e:
            print(f"[WARNING] No EC2 instances access or error in {self.current_region}: {str(e)}")
        return instances_data

    def get_s3_buckets(self):
        buckets_data = []
        try:
            buckets = self.s3.list_buckets()['Buckets']
            for bucket in buckets:
                bucket_name = bucket['Name']
                bucket_info = {
                    "bucket_name": bucket_name,
                    "creation_date": self.format_date(bucket['CreationDate']),
                    "region": "Unknown",
                    "object_count": 0,
                    "size_bytes": 0
                }
                
                try:
                    loc = self.s3.get_bucket_location(Bucket=bucket_name)['LocationConstraint']
                    bucket_info['region'] = loc if loc else 'us-east-1'
                    
                    paginator = self.s3.get_paginator('list_objects_v2')
                    for page in paginator.paginate(Bucket=bucket_name):
                        if 'Contents' in page:
                            bucket_info['object_count'] += len(page['Contents'])
                            bucket_info['size_bytes'] += sum(obj['Size'] for obj in page['Contents'])
                            
                except ClientError as e:
                    print(f"[ERROR] Failed to access S3 bucket '{bucket_name}': {e.response['Error']['Code']}")
                    
                buckets_data.append(bucket_info)
        except ClientError as e:
            print(f"[WARNING] Access denied for S3 operations - skipping bucket enumeration")
        return buckets_data

    def get_security_groups(self):
        sgs_data = []
        try:
            sgs = self.ec2.describe_security_groups()['SecurityGroups']
            for sg in sgs:
                sg_info = {
                    "group_id": sg['GroupId'],
                    "group_name": sg['GroupName'],
                    "description": sg['Description'],
                    "vpc_id": sg.get('VpcId'),
                    "inbound_rules": [],
                    "outbound_rules": []
                }
                
                for rule in sg.get('IpPermissions', []):
                    protocol = rule.get('IpProtocol', 'all')
                    if protocol == '-1': protocol = 'all'
                    
                    from_port = rule.get('FromPort', 'all')
                    to_port = rule.get('ToPort', 'all')
                    port_range = f"{from_port}-{to_port}" if from_port != 'all' else "all"
                    if from_port == to_port and from_port != 'all':
                        port_range = str(from_port)
                        
                    sources = [ip['CidrIp'] for ip in rule.get('IpRanges', [])]
                    for source in sources:
                        sg_info['inbound_rules'].append({
                            "protocol": protocol,
                            "port_range": port_range,
                            "source": source
                        })
                        
                for rule in sg.get('IpPermissionsEgress', []):
                    protocol = rule.get('IpProtocol', 'all')
                    if protocol == '-1': protocol = 'all'
                    
                    from_port = rule.get('FromPort', 'all')
                    to_port = rule.get('ToPort', 'all')
                    port_range = f"{from_port}-{to_port}" if from_port != 'all' else "all"
                    if from_port == to_port and from_port != 'all':
                        port_range = str(from_port)
                        
                    destinations = [ip['CidrIp'] for ip in rule.get('IpRanges', [])]
                    for dest in destinations:
                        sg_info['outbound_rules'].append({
                            "protocol": protocol,
                            "port_range": port_range,
                            "destination": dest
                        })
                
                sgs_data.append(sg_info)
        except ClientError as e:
            print(f"[WARNING] Access denied for Security Group operations")
        return sgs_data

    def generate_report(self):
        account_id, user_arn = self.check_auth()
        
        iam_users = self.get_iam_users()
        ec2_instances = self.get_ec2_instances()
        s3_buckets = self.get_s3_buckets()
        security_groups = self.get_security_groups()
        
        report = {
            "account_info": {
                "account_id": account_id,
                "user_arn": user_arn,
                "region": self.current_region,
                "scan_timestamp": datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            },
            "resources": {
                "iam_users": iam_users,
                "ec2_instances": ec2_instances,
                "s3_buckets": s3_buckets,
                "security_groups": security_groups
            },
            "summary": {
                "total_users": len(iam_users),
                "running_instances": sum(1 for i in ec2_instances if i['state'] == 'running'),
                "total_buckets": len(s3_buckets),
                "security_groups": len(security_groups)
            }
        }
        return report

def print_table(report):
    acc = report['account_info']
    print(f"AWS Account: {acc['account_id']} ({acc['region']})")
    print(f"Scan Time: {acc['scan_timestamp'].replace('T', ' ').replace('Z', ' UTC')}\n")
    
    # IAM Users
    users = report['resources']['iam_users']
    print(f"IAM USERS ({len(users)} total)")
    print(f"{'Username':<20} {'Create Date':<20} {'Last Activity':<20} {'Policies'}")
    for u in users:
        c_date = u['create_date'][:10] if u['create_date'] else "-"
        l_act = u['last_activity'][:10] if u.get('last_activity') else "-"
        print(f"{u['username']:<20} {c_date:<20} {l_act:<20} {len(u['attached_policies'])}")
    print()
    
    # EC2 Instances
    ec2s = report['resources']['ec2_instances']
    running = report['summary']['running_instances']
    stopped = len(ec2s) - running
    print(f"EC2 INSTANCES ({running} running, {stopped} stopped)")
    print(f"{'Instance ID':<20} {'Type':<11} {'State':<10} {'Public IP':<16} {'Launch Time'}")
    for i in ec2s:
        pub_ip = i.get('public_ip') or "-"
        l_time = i['launch_time'][:16].replace('T', ' ') if i['launch_time'] else "-"
        print(f"{i['instance_id']:<20} {i['instance_type']:<11} {i['state']:<10} {pub_ip:<16} {l_time}")
    print()
    
    # S3 Buckets
    buckets = report['resources']['s3_buckets']
    print(f"S3 BUCKETS ({len(buckets)} total)")
    print(f"{'Bucket Name':<24} {'Region':<11} {'Created':<13} {'Objects':<10} {'Size (MB)'}")
    for b in buckets:
        c_date = b['creation_date'][:10] if b['creation_date'] else "-"
        size_mb = b['size_bytes'] / (1024 * 1024)
        print(f"{b['bucket_name']:<24} {b['region']:<11} {c_date:<13} {b['object_count']:<10} ~{size_mb:.1f}")
    print()
    
    # Security Groups
    sgs = report['resources']['security_groups']
    print(f"SECURITY GROUPS ({len(sgs)} total)")
    print(f"{'Group ID':<16} {'Name':<14} {'VPC ID':<15} {'Inbound Rules'}")
    for sg in sgs:
        name = sg['group_name'][:13] + ".." if len(sg['group_name']) > 14 else sg['group_name']
        print(f"{sg['group_id']:<16} {name:<14} {sg.get('vpc_id','-'):<15} {len(sg['inbound_rules'])}")


def main():
    parser = argparse.ArgumentParser(description="AWS Resource Inspector")
    parser.add_argument("--region", help="AWS region to inspect", default=None)
    parser.add_argument("--output", help="Output file path", default=None)
    parser.add_argument("--format", choices=['json', 'table'], default='json', help="Output format")
    args = parser.parse_args()

    region = args.region or os.environ.get('AWS_DEFAULT_REGION')

    inspector = AWSInspector(region=region)
    report = inspector.generate_report()

    if args.format == 'json':
        output_str = json.dumps(report, indent=2, cls=DateTimeEncoder)
    else:
        import io
        old_stdout = sys.stdout
        sys.stdout = io.StringIO()
        print_table(report)
        output_str = sys.stdout.getvalue()
        sys.stdout = old_stdout
        
        if not args.output:
            print(output_str, end="")
            return

    if args.output:
        try:
            with open(args.output, 'w', encoding='utf-8') as f:
                f.write(output_str)
            print(f"Results successfully saved to {args.output}")
        except Exception as e:
            print(f"[ERROR] Could not write to file {args.output}: {str(e)}")
            sys.exit(1)
    else:
        if args.format == 'json':
            print(output_str)

if __name__ == "__main__":
    main()